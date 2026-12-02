from datetime import date

import pytest

from house_estate.config import AppConfig, UnknownRegionError
from house_estate.models import (
    Complex,
    DealType,
    PriceRecord,
    PriceSourceKind,
    SearchRequest,
)
from house_estate.search import ReferencePriceError, lookback_start, search

TODAY = date(2026, 12, 2)

CONFIG = AppConfig.model_validate(
    {
        "tiers": [
            {"tier": 1, "regions": [{"name": "강남구", "lawd_cd": "11680"},
                                    {"name": "서초구", "lawd_cd": "11650"}]},
            {"tier": 2, "regions": [{"name": "마포구", "lawd_cd": "11440"},
                                    {"name": "성동구", "lawd_cd": "11200"}]},
            {"tier": 3, "regions": [{"name": "은평(녹번 아래)", "lawd_cd": "11380",
                                     "dongs": ["녹번동", "응암동"]}]},
            {"tier": 4, "regions": [{"name": "은평(녹번 위)", "lawd_cd": "11380",
                                     "dongs": ["불광동"]}]},
        ],
        "rent_conversion_rate": 0.05,
        "lookback_months": 6,
    }
)

COMPLEXES = {
    c.id: c
    for c in [
        Complex(id="gn-a", name="강남A", lawd_cd="11680"),
        Complex(id="gn-b", name="강남B", lawd_cd="11680"),
        Complex(id="sc-a", name="서초A", lawd_cd="11650"),
        Complex(id="mp-a", name="마포A", lawd_cd="11440"),
        Complex(id="sd-a", name="성동A", lawd_cd="11200"),
        Complex(id="ep-low", name="은평아래", lawd_cd="11380", dong="응암동"),
        Complex(id="ep-high", name="은평위", lawd_cd="11380", dong="불광동"),
        Complex(id="ep-none", name="은평진관", lawd_cd="11380", dong="진관동"),
    ]
}


def deal(cid: str, amount: int, d: date = date(2026, 10, 1), area: float = 84.9,
         deal_type: DealType = DealType.SALE, rent: int | None = None) -> PriceRecord:
    return _rec(cid, amount, d, area, deal_type, rent, PriceSourceKind.MOLIT_DEAL)


def ask(cid: str, amount: int, d: date = date(2026, 11, 20), area: float = 84.9,
        deal_type: DealType = DealType.SALE, rent: int | None = None) -> PriceRecord:
    return _rec(cid, amount, d, area, deal_type, rent, PriceSourceKind.ASK)


def _rec(cid: str, amount: int, d: date, area: float, deal_type: DealType,
         rent: int | None, source: PriceSourceKind) -> PriceRecord:
    if deal_type is DealType.SALE:
        return PriceRecord(complex_id=cid, deal_type=deal_type, source=source,
                           area_m2=area, deal_date=d, price=amount)
    return PriceRecord(complex_id=cid, deal_type=deal_type, source=source, area_m2=area,
                       deal_date=d, deposit=amount, monthly_rent=rent or 0)


def run(req: SearchRequest, records: list[PriceRecord]):  # type: ignore[no-untyped-def]
    return search(req, CONFIG, COMPLEXES, records, today=TODAY)


def sale_req(region: str = "마포구", price: int = 150_000, **kw: object) -> SearchRequest:
    return SearchRequest(region=region, deal_type=DealType.SALE, price=price, **kw)


# --- 대상 지역 선정 ---------------------------------------------------------

def test_targets_are_same_or_pricier_tiers_except_input() -> None:
    resp = run(sale_req("마포구"), [])
    assert [r.name for r in resp.target_regions] == ["강남구", "서초구", "성동구"]
    assert resp.input_region.tier == 2


def test_top_tier_compares_with_other_top_tier_regions() -> None:
    resp = run(sale_req("강남구"), [deal("gn-a", 100_000), deal("sc-a", 100_000)])
    assert [r.name for r in resp.target_regions] == ["서초구"]
    assert [r.complex.id for r in resp.results] == ["sc-a"]


def test_unknown_region_raises() -> None:
    with pytest.raises(UnknownRegionError):
        run(sale_req("없는구"), [])


def test_input_region_and_cheaper_tiers_are_ignored() -> None:
    records = [deal(c, 10_000) for c in ["mp-a", "sd-a", "gn-a", "ep-low"]]
    resp = run(sale_req("마포구"), records)
    assert sorted(r.complex.id for r in resp.results) == ["gn-a", "sd-a"]


def test_district_split_by_dong() -> None:
    records = [deal(c, 10_000) for c in ["ep-low", "ep-high", "ep-none"]]
    resp = run(sale_req("은평(녹번 위)"), records)
    # 같은 구라도 녹번 아래(3급지)는 대상, 자기 지역과 설정에 없는 진관동은 제외
    assert [r.complex.id for r in resp.results] == ["ep-low"]
    assert resp.results[0].region_name == "은평(녹번 아래)"
    assert resp.results[0].region_tier == 3


# --- 가격 비교 --------------------------------------------------------------

def test_only_strictly_cheaper_are_returned() -> None:
    records = [deal("gn-a", 149_999), deal("gn-b", 150_000), deal("sc-a", 160_000)]
    resp = run(sale_req(price=150_000), records)
    assert [r.complex.id for r in resp.results] == ["gn-a"]
    assert resp.results[0].cheaper_by == 1


def test_deal_types_are_not_mixed() -> None:
    records = [deal("gn-a", 50_000, deal_type=DealType.JEONSE)]
    assert run(sale_req(price=150_000), records).results == []


def test_jeonse_compares_deposit() -> None:
    records = [deal("gn-a", 79_000, deal_type=DealType.JEONSE),
               deal("gn-b", 81_000, deal_type=DealType.JEONSE)]
    req = SearchRequest(region="마포구", deal_type=DealType.JEONSE, deposit=80_000)
    assert [r.complex.id for r in run(req, records).results] == ["gn-a"]


def test_monthly_rent_uses_converted_deposit() -> None:
    # 입력: 보증금 1억 + 월세 200 → 10,000 + 200*12/0.05 = 58,000
    req = SearchRequest(region="마포구", deal_type=DealType.MONTHLY,
                        deposit=10_000, monthly_rent=200)
    records = [
        # 5,000 + 250*12/0.05 = 65,000 → 더 비쌈
        deal("gn-a", 5_000, deal_type=DealType.MONTHLY, rent=250),
        # 30,000 + 100*12/0.05 = 54,000 → 더 쌈
        deal("gn-b", 30_000, deal_type=DealType.MONTHLY, rent=100),
    ]
    resp = run(req, records)
    assert resp.input_amount == 58_000
    assert [r.complex.id for r in resp.results] == ["gn-b"]
    assert resp.results[0].representative.amount == 54_000
    assert resp.results[0].cheaper_by == 4_000
    assert "환산보증금" in resp.amount_note


# --- 대표 가격 선택 ---------------------------------------------------------

def test_ask_price_has_priority_over_deal() -> None:
    records = [deal("gn-a", 140_000), ask("gn-a", 145_000), ask("gn-a", 147_000)]
    item = run(sale_req(), records).results[0]
    assert item.representative.source is PriceSourceKind.ASK
    assert item.representative.amount == 145_000  # 가장 낮은 호가
    assert item.reference is not None
    assert item.reference.source is PriceSourceKind.MOLIT_DEAL
    assert item.reference.amount == 140_000


def test_ask_above_input_excludes_complex_even_if_deal_is_cheaper() -> None:
    records = [deal("gn-a", 140_000), ask("gn-a", 155_000)]
    assert run(sale_req(), records).results == []


def test_falls_back_to_most_recent_deal() -> None:
    records = [deal("gn-a", 120_000, d=date(2026, 8, 1)),
               deal("gn-a", 140_000, d=date(2026, 11, 1))]
    item = run(sale_req(), records).results[0]
    assert item.representative.source is PriceSourceKind.MOLIT_DEAL
    assert item.representative.amount == 140_000
    assert item.reference is None


def test_records_older_than_lookback_are_ignored() -> None:
    assert lookback_start(TODAY, 6) == date(2026, 7, 1)
    records = [deal("gn-a", 100_000, d=date(2026, 6, 30)), ask("gn-b", 100_000,
                                                               d=date(2026, 6, 1))]
    assert run(sale_req(), records).results == []


def test_lookback_start_crosses_year() -> None:
    assert lookback_start(date(2026, 2, 15), 6) == date(2025, 9, 1)
    assert lookback_start(date(2026, 2, 15), 1) == date(2026, 2, 1)


# --- 평형 구분과 면적 필터 --------------------------------------------------

def test_each_area_type_is_a_separate_result() -> None:
    records = [deal("gn-a", 100_000, area=59.97), deal("gn-a", 140_000, area=84.99),
               deal("gn-a", 141_000, area=84.95)]
    resp = run(sale_req(), records)
    assert sorted(r.area_m2 for r in resp.results) == [59.97, 84.99]
    assert len(resp.results) == 2


def test_area_filter() -> None:
    records = [deal("gn-a", 100_000, area=59.9), deal("gn-b", 140_000, area=84.9)]
    resp = run(sale_req(area_m2=84.0, area_tolerance=0.1), records)
    assert [r.complex.id for r in resp.results] == ["gn-b"]


# --- 정렬 -------------------------------------------------------------------

def test_sorted_by_tier_then_closest_to_budget() -> None:
    records = [deal("sd-a", 149_500), deal("sc-a", 149_000), deal("gn-a", 100_000),
               deal("gn-b", 140_000)]
    resp = run(sale_req(), records)
    assert [r.complex.id for r in resp.results] == ["sc-a", "gn-b", "gn-a", "sd-a"]
    assert [r.region_tier for r in resp.results] == [1, 1, 1, 2]


# --- 기준 단지로 금액 정하기 ------------------------------------------------

def test_reference_complex_sets_input_amount() -> None:
    records = [deal("mp-a", 130_000), ask("mp-a", 135_000),
               deal("gn-a", 133_000), deal("gn-b", 136_000)]
    req = SearchRequest(region="마포구", deal_type=DealType.SALE, complex_id="mp-a")
    resp = run(req, records)
    assert resp.input_amount == 135_000  # 기준 단지도 호가 우선
    assert [r.complex.id for r in resp.results] == ["gn-a"]


def test_reference_complex_with_several_areas_needs_area() -> None:
    records = [deal("mp-a", 90_000, area=59.9), deal("mp-a", 130_000, area=84.9)]
    req = SearchRequest(region="마포구", deal_type=DealType.SALE, complex_id="mp-a")
    with pytest.raises(ReferencePriceError, match="면적"):
        run(req, records)
    req2 = req.model_copy(update={"area_m2": 59.9})
    assert run(req2, records).input_amount == 90_000


def test_reference_complex_must_be_in_input_region() -> None:
    req = SearchRequest(region="마포구", deal_type=DealType.SALE, complex_id="gn-a")
    with pytest.raises(ReferencePriceError):
        run(req, [deal("gn-a", 1)])


def test_reference_complex_without_prices() -> None:
    req = SearchRequest(region="마포구", deal_type=DealType.SALE, complex_id="mp-a")
    with pytest.raises(ReferencePriceError, match="가격"):
        run(req, [])


def test_explicit_amount_wins_over_reference_complex() -> None:
    req = SearchRequest(region="마포구", deal_type=DealType.SALE, complex_id="mp-a",
                        price=120_000)
    resp = run(req, [deal("mp-a", 130_000), deal("gn-a", 125_000)])
    assert resp.input_amount == 120_000
    assert resp.results == []


def test_reference_complex_in_split_district() -> None:
    req = SearchRequest(region="은평(녹번 위)", deal_type=DealType.SALE, complex_id="ep-high")
    assert run(req, [deal("ep-high", 70_000)]).input_amount == 70_000
    wrong = req.model_copy(update={"complex_id": "ep-low"})
    with pytest.raises(ReferencePriceError):
        run(wrong, [deal("ep-low", 70_000)])
