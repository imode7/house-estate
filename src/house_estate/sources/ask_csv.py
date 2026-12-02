"""호가 CSV 가져오기.

사람이 확인한 호가를 아래 형식의 CSV로 가져옵니다. 금액은 만원 단위입니다.

    lawd_cd,dong,complex_name,deal_type,area_m2,floor,price,deposit,monthly_rent,checked_date
    11680,대치동,래미안대치팰리스,매매,84.97,12,330000,,,2026-11-20
    11680,대치동,은마,전세,76.79,,,"52,000",,2026-11-20
    11680,대치동,은마,월세,76.79,,,10000,200,2026-11-20

deal_type 은 매매/전세/월세 또는 sale/jeonse/monthly 를 씁니다.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import date

from ..matching import ComplexMatcher, MatchMethod
from ..models import Complex, DealType, PriceRecord, PriceSourceKind
from .base import SourceRow, complex_id

REQUIRED_COLUMNS = {"lawd_cd", "complex_name", "deal_type", "area_m2", "checked_date"}

_DEAL_TYPES = {
    "매매": DealType.SALE,
    "전세": DealType.JEONSE,
    "월세": DealType.MONTHLY,
    **{t.value: t for t in DealType},
}


class AskCsvError(ValueError):
    pass


@dataclass(frozen=True)
class AskRow:
    """호가 한 건. CSV와 네이버 부동산 수집이 함께 씁니다."""

    ref: str  # 보고용 위치 표시 (예: "3행", "네이버 매물 2512345678")
    lawd_cd: str
    dong: str
    complex_name: str
    deal_type: DealType
    area_m2: float
    floor: int | None
    price: int | None
    deposit: int | None
    monthly_rent: int | None
    checked_date: date


@dataclass
class AskImport:
    rows: list[SourceRow] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)  # 형식 오류
    unmatched: list[str] = field(default_factory=list)  # 국토부 단지와 짝짓지 못한 행
    methods: dict[MatchMethod, int] = field(default_factory=dict)
    added_new: int = 0

    @property
    def matched_count(self) -> int:
        return sum(self.methods.values())

    @property
    def match_rate(self) -> float:
        total = self.matched_count + len(self.unmatched) + self.added_new
        return self.matched_count / total if total else 1.0


def _amount(raw: str | None) -> int | None:
    raw = (raw or "").replace(",", "").strip()
    return int(raw) if raw else None


def parse_ask_csv(text: str) -> tuple[list[AskRow], list[str]]:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
    if missing:
        raise AskCsvError(f"호가 CSV에 필요한 열이 없습니다: {sorted(missing)}")

    rows: list[AskRow] = []
    errors: list[str] = []
    for line, raw in enumerate(reader, start=2):
        try:
            deal_type = _DEAL_TYPES.get((raw["deal_type"] or "").strip().lower())
            if deal_type is None:
                raise ValueError(f"알 수 없는 거래 유형 '{raw['deal_type']}'")
            lawd = (raw["lawd_cd"] or "").strip()
            if not (len(lawd) == 5 and lawd.isdigit()):
                raise ValueError(f"지역 코드가 5자리 숫자가 아닙니다: '{lawd}'")
            floor_raw = (raw.get("floor") or "").strip()
            rows.append(
                AskRow(
                    ref=f"{line}행",
                    lawd_cd=lawd,
                    dong=(raw.get("dong") or "").strip(),
                    complex_name=(raw["complex_name"] or "").strip(),
                    deal_type=deal_type,
                    area_m2=float(raw["area_m2"]),
                    floor=int(floor_raw) if floor_raw else None,
                    price=_amount(raw.get("price")),
                    deposit=_amount(raw.get("deposit")),
                    monthly_rent=_amount(raw.get("monthly_rent")),
                    checked_date=date.fromisoformat((raw["checked_date"] or "").strip()),
                )
            )
        except (ValueError, TypeError) as e:
            errors.append(f"{line}행: {e}")
    return rows, errors


def build_ask_rows(
    text: str, known_complexes: list[Complex], *, allow_new: bool = False
) -> AskImport:
    """CSV를 읽어 국토부 단지와 짝짓습니다."""
    parsed, errors = parse_ask_csv(text)
    return match_ask_rows(parsed, known_complexes, allow_new=allow_new, errors=errors)


def match_ask_rows(
    parsed: list[AskRow],
    known_complexes: list[Complex],
    *,
    allow_new: bool = False,
    errors: list[str] | None = None,
) -> AskImport:
    """호가를 국토부 단지와 짝지어 저장할 기록으로 바꿉니다.

    짝을 못 찾은 호가는 기본적으로 건너뛰고 unmatched 에 남깁니다.
    allow_new=True 면 새 단지로 추가합니다 (같은 단지가 두 번 생길 수 있으니 주의).
    """
    result = AskImport(errors=list(errors or []))
    matcher = ComplexMatcher(known_complexes)

    for row in parsed:
        match = matcher.match(row.lawd_cd, row.dong, row.complex_name)
        if match is not None:
            cx = match.complex
            result.methods[match.method] = result.methods.get(match.method, 0) + 1
        elif allow_new:
            cx = Complex(
                id=complex_id(row.lawd_cd, row.dong, row.complex_name),
                name=row.complex_name,
                lawd_cd=row.lawd_cd,
                dong=row.dong,
            )
            result.added_new += 1
        else:
            result.unmatched.append(f"{row.ref}: {row.complex_name} ({row.lawd_cd} {row.dong})")
            continue
        try:
            record = PriceRecord(
                complex_id=cx.id,
                deal_type=row.deal_type,
                source=PriceSourceKind.ASK,
                area_m2=row.area_m2,
                floor=row.floor,
                deal_date=row.checked_date,
                price=row.price,
                deposit=row.deposit,
                monthly_rent=row.monthly_rent if row.deal_type is not DealType.JEONSE else 0,
            )
        except ValueError as e:
            result.errors.append(f"{row.ref}: {e}")
            continue
        result.rows.append(SourceRow(complex=cx, record=record))
    return result
