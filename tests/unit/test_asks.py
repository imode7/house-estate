from datetime import date

import pytest

from house_estate.matching import ComplexMatcher, MatchMethod
from house_estate.models import Complex, DealType, PriceSourceKind
from house_estate.sources.ask_csv import AskCsvError, build_ask_rows, parse_ask_csv
from house_estate.sources.base import complex_id
from tests.conftest import FIXTURES


def cx(lawd: str, dong: str, name: str) -> Complex:
    return Complex(id=complex_id(lawd, dong, name), name=name, lawd_cd=lawd, dong=dong)


KNOWN = [
    cx("11680", "대치동", "래미안대치팰리스"),
    cx("11680", "대치동", "은마"),
    cx("11680", "개포동", "래미안블레스티지"),
    cx("11650", "반포동", "래미안퍼스티지"),
]


def test_match_exact_name_and_prefix() -> None:
    m = ComplexMatcher(KNOWN)
    exact = m.match("11680", "대치동", "은마 아파트")
    assert exact is not None and exact.method is MatchMethod.EXACT
    by_name = m.match("11680", "", "은마")
    assert by_name is not None and by_name.method is MatchMethod.NAME
    prefix = m.match("11680", "대치동", "래미안대치팰리스1단지")
    assert prefix is not None and prefix.method is MatchMethod.PREFIX
    assert prefix.complex.name == "래미안대치팰리스"


def test_match_rejects_ambiguous_or_short_or_other_region() -> None:
    m = ComplexMatcher(KNOWN)
    assert m.match("11680", "", "래미안") is None  # 짧은 이름
    assert m.match("11440", "", "은마") is None  # 다른 지역
    dup = ComplexMatcher([cx("11680", "대치동", "현대"), cx("11680", "압구정동", "현대")])
    assert dup.match("11680", "", "현대") is None
    assert dup.match("11680", "압구정동", "현대") is not None


def test_parse_ask_csv_reports_bad_rows() -> None:
    rows, errors = parse_ask_csv((FIXTURES / "asks" / "asks_sample.csv").read_text())
    assert len(rows) == 4
    assert errors == ["6행: 알 수 없는 거래 유형 '임대'"]
    assert rows[0].price == 330_000
    assert rows[0].checked_date == date(2026, 11, 20)


def test_parse_ask_csv_missing_columns() -> None:
    with pytest.raises(AskCsvError, match="checked_date"):
        parse_ask_csv("lawd_cd,complex_name,deal_type,area_m2\n")


def test_build_ask_rows_matches_and_skips_unknown() -> None:
    result = build_ask_rows((FIXTURES / "asks" / "asks_sample.csv").read_text(), KNOWN)
    assert len(result.rows) == 3
    assert result.unmatched == ["5행: 없는단지 (11680 역삼동)"]
    assert result.match_rate == pytest.approx(3 / 4)
    first = result.rows[0]
    assert first.complex.name == "래미안대치팰리스"
    assert first.record.source is PriceSourceKind.ASK
    assert first.record.deal_type is DealType.SALE
    monthly = result.rows[2].record
    assert (monthly.deposit, monthly.monthly_rent) == (10_000, 200)


def test_build_ask_rows_allow_new() -> None:
    result = build_ask_rows((FIXTURES / "asks" / "asks_sample.csv").read_text(), KNOWN,
                            allow_new=True)
    assert len(result.rows) == 4
    assert result.added_new == 1
    assert result.unmatched == []


def test_build_ask_rows_reports_missing_amount() -> None:
    text = (
        "lawd_cd,dong,complex_name,deal_type,area_m2,price,checked_date\n"
        "11680,대치동,은마,매매,76.79,,2026-11-20\n"
    )
    result = build_ask_rows(text, KNOWN)
    assert result.rows == []
    assert result.errors and "price" in result.errors[0]
