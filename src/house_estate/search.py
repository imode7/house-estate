"""핵심 비교 로직. 외부 I/O 없이 메모리 데이터만 다룹니다."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import date

from .config import AppConfig, Region
from .models import (
    DEAL_TYPE_LABELS,
    Complex,
    DealType,
    PriceQuote,
    PriceRecord,
    PriceSourceKind,
    SearchRequest,
    SearchResponse,
    SearchResultItem,
    TargetRegion,
    comparable_amount,
    record_amount,
)

GroupKey = tuple[str, int]  # (complex_id, 반올림한 전용면적) = 단지의 한 평형


class ReferencePriceError(ValueError):
    """기준 단지에서 입력 금액을 정할 수 없을 때."""


def lookback_start(today: date, months: int) -> date:
    """이번 달을 포함해 최근 months 개월의 시작일."""
    index = today.year * 12 + (today.month - 1) - (months - 1)
    return date(index // 12, index % 12 + 1, 1)


def _quote(record: PriceRecord, rate: float) -> PriceQuote:
    return PriceQuote(
        source=record.source,
        amount=record_amount(record, rate),
        price=record.price,
        deposit=record.deposit,
        monthly_rent=record.monthly_rent,
        deal_date=record.deal_date,
        floor=record.floor,
        area_m2=record.area_m2,
    )


def representative_quotes(
    records: list[PriceRecord], rate: float
) -> tuple[PriceQuote, PriceQuote | None] | None:
    """한 평형의 (대표 가격, 참고 가격).

    1. 호가가 있으면 가장 낮은 호가가 대표, 가장 최근 실거래가 참고
    2. 호가가 없으면 가장 최근 실거래가 대표 (같은 날이면 낮은 금액)
    3. 둘 다 없으면 None
    """
    asks = [_quote(r, rate) for r in records if r.source is PriceSourceKind.ASK]
    deals = [_quote(r, rate) for r in records if r.source is PriceSourceKind.MOLIT_DEAL]
    latest_deal = max(deals, key=lambda q: (q.deal_date, -q.amount)) if deals else None
    if asks:
        return min(asks, key=lambda q: q.amount), latest_deal
    if latest_deal is not None:
        return latest_deal, None
    return None


def _area_ok(area: float, req: SearchRequest) -> bool:
    if req.area_m2 is None:
        return True
    return abs(area - req.area_m2) <= req.area_m2 * req.area_tolerance


def _group(records: Iterable[PriceRecord]) -> dict[GroupKey, list[PriceRecord]]:
    groups: dict[GroupKey, list[PriceRecord]] = defaultdict(list)
    for r in records:
        groups[(r.complex_id, round(r.area_m2))].append(r)
    return groups


def _filter(records: Iterable[PriceRecord], req: SearchRequest, since: date) -> list[PriceRecord]:
    return [
        r
        for r in records
        if r.deal_type is req.deal_type and r.deal_date >= since and _area_ok(r.area_m2, req)
    ]


def _has_explicit_amount(req: SearchRequest) -> bool:
    if req.deal_type is DealType.SALE:
        return req.price is not None
    if req.deal_type is DealType.JEONSE:
        return req.deposit is not None
    return req.deposit is not None and req.monthly_rent is not None


def resolve_input_amount(
    req: SearchRequest,
    config: AppConfig,
    complexes: Mapping[str, Complex],
    records: list[PriceRecord],
) -> int:
    rate = config.rent_conversion_rate
    if _has_explicit_amount(req):
        return comparable_amount(
            req.deal_type,
            price=req.price,
            deposit=req.deposit,
            monthly_rent=req.monthly_rent,
            rent_conversion_rate=rate,
        )
    assert req.complex_id is not None  # SearchRequest 검증에서 보장
    ref = complexes.get(req.complex_id)
    if ref is None or not config.region(req.region).contains(ref.lawd_cd, ref.dong):
        raise ReferencePriceError(f"입력 지역에 없는 기준 단지입니다: {req.complex_id}")
    groups = _group(r for r in records if r.complex_id == ref.id)
    if not groups:
        label = DEAL_TYPE_LABELS[req.deal_type]
        raise ReferencePriceError(f"기준 단지 '{ref.name}'에 최근 {label} 가격이 없습니다")
    if len(groups) > 1:
        areas = sorted({k[1] for k in groups})
        raise ReferencePriceError(
            f"기준 단지 '{ref.name}'에 평형이 여러 개입니다. 면적(area_m2)을 지정하세요: {areas}㎡"
        )
    quotes = representative_quotes(next(iter(groups.values())), rate)
    assert quotes is not None
    return quotes[0].amount


def amount_note(deal_type: DealType, rate: float) -> str:
    if deal_type is DealType.SALE:
        return "매매가 기준으로 비교합니다."
    if deal_type is DealType.JEONSE:
        return "전세 보증금 기준으로 비교합니다."
    return (
        f"월세는 환산보증금(보증금 + 월세 × 12 ÷ {rate:.1%})으로 바꿔 비교합니다."
    )


def _target(region: Region) -> TargetRegion:
    return TargetRegion(
        name=region.name, lawd_cd=region.lawd_cd, tier=region.tier, dongs=region.dongs
    )


def search(
    req: SearchRequest,
    config: AppConfig,
    complexes: Mapping[str, Complex],
    records: Iterable[PriceRecord],
    *,
    today: date,
) -> SearchResponse:
    rate = config.rent_conversion_rate
    input_region = config.region(req.region)
    targets = config.comparison_targets(req.region)
    since = lookback_start(today, config.lookback_months)

    relevant = _filter(records, req, since)
    input_amount = resolve_input_amount(req, config, complexes, relevant)

    # 단지마다 속한 지역을 찾아, 검색 대상 지역에 속한 단지만 남깁니다
    target_names = {r.name for r in targets}
    region_of: dict[str, Region] = {}
    for cx in complexes.values():
        area = config.area_of(cx.lawd_cd, cx.dong)
        if area is not None and area.name in target_names:
            region_of[cx.id] = area
    target_records = [r for r in relevant if r.complex_id in region_of]

    results: list[SearchResultItem] = []
    for (complex_id, _), group in _group(target_records).items():
        quotes = representative_quotes(group, rate)
        if quotes is None:
            continue
        rep, ref = quotes
        if rep.amount >= input_amount:
            continue
        area = region_of[complex_id]
        results.append(
            SearchResultItem(
                complex=complexes[complex_id],
                region_name=area.name,
                region_tier=area.tier,
                area_m2=rep.area_m2,
                representative=rep,
                reference=ref,
                cheaper_by=input_amount - rep.amount,
            )
        )

    # 비싼 급지 먼저, 같은 급지 안에서는 입력 금액에 가까운(비싼) 순서
    results.sort(key=lambda it: (it.region_tier, it.cheaper_by, it.complex.name))

    return SearchResponse(
        input_amount=input_amount,
        input_region=_target(input_region),
        deal_type=req.deal_type,
        target_regions=[_target(r) for r in targets],
        since=since,
        amount_note=amount_note(req.deal_type, rate),
        results=results,
    )
