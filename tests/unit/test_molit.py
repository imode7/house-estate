from datetime import date
from pathlib import Path

import httpx
import pytest
import respx

from house_estate.models import DealType, PriceSourceKind
from house_estate.sources.base import complex_id, normalize_name
from house_estate.sources.molit import (
    RENT_URL,
    TRADE_URL,
    MolitApiError,
    MolitClient,
    normalize_service_key,
    parse_rent_xml,
    parse_trade_xml,
)

FIXTURES = Path(__file__).parents[1] / "fixtures" / "molit"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parse_trade_amounts_and_fields() -> None:
    page = parse_trade_xml(fixture("trade_11680_202610.xml"), "11680")
    assert page.total_count == 3
    assert len(page.rows) == 2
    first = page.rows[0]
    assert first.complex.name == "래미안대치팰리스"
    assert first.complex.dong == "대치동"
    assert first.complex.build_year == 2015
    assert first.complex.id == complex_id("11680", "대치동", "래미안대치팰리스")
    rec = first.record
    assert rec.deal_type is DealType.SALE
    assert rec.source is PriceSourceKind.MOLIT_DEAL
    assert rec.price == 345_000  # "   345,000" → 쉼표·공백 제거
    assert rec.area_m2 == 84.97
    assert rec.floor == 15
    assert rec.deal_date == date(2026, 10, 12)


def test_parse_trade_skips_cancelled_deals() -> None:
    page = parse_trade_xml(fixture("trade_11680_202610.xml"), "11680")
    assert page.skipped == 1
    assert all(r.record.price != 250_000 for r in page.rows)


def test_parse_rent_classifies_jeonse_and_monthly() -> None:
    page = parse_rent_xml(fixture("rent_11680_202610.xml"), "11680")
    jeonse, monthly = (r.record for r in page.rows)
    assert jeonse.deal_type is DealType.JEONSE
    assert jeonse.deposit == 55_000
    assert jeonse.monthly_rent == 0
    assert monthly.deal_type is DealType.MONTHLY
    assert (monthly.deposit, monthly.monthly_rent) == (100_000, 250)


def test_trade_and_rent_share_complex_id() -> None:
    trade = parse_trade_xml(fixture("trade_11680_202610.xml"), "11680")
    rent = parse_rent_xml(fixture("rent_11680_202610.xml"), "11680")
    assert {r.complex.id for r in trade.rows} == {r.complex.id for r in rent.rows}


def test_empty_result() -> None:
    page = parse_trade_xml(fixture("empty.xml"), "11680")
    assert page.rows == []
    assert page.total_count == 0


@pytest.mark.parametrize(
    ("name", "message"),
    [("error_result_code.xml", "NO_DATA"),
     ("error_gateway.xml", "SERVICE_KEY_IS_NOT_REGISTERED_ERROR")],
)
def test_error_responses_raise(name: str, message: str) -> None:
    with pytest.raises(MolitApiError, match=message):
        parse_trade_xml(fixture(name), "11680")


def test_invalid_xml_raises() -> None:
    with pytest.raises(MolitApiError):
        parse_trade_xml("<html>Bad Gateway", "11680")


def test_invalid_item_is_skipped_not_fatal() -> None:
    xml = fixture("trade_11680_202610.xml").replace("<excluUseAr>84.97", "<excluUseAr>abc")
    page = parse_trade_xml(xml, "11680")
    assert len(page.rows) == 1
    assert page.skipped == 2


def _page_xml(items: int, page_no: int, total: int) -> str:
    item = (
        "<item><aptNm>A{n}</aptNm><dealAmount>1,000</dealAmount><dealDay>1</dealDay>"
        "<dealMonth>10</dealMonth><dealYear>2026</dealYear><excluUseAr>59.9</excluUseAr>"
        "<floor>1</floor><sggCd>11680</sggCd><umdNm>역삼동</umdNm><cdealType> </cdealType></item>"
    )
    body = "".join(item.format(n=f"{page_no}-{i}") for i in range(items))
    return (
        "<response><header><resultCode>000</resultCode><resultMsg>OK</resultMsg></header>"
        f"<body><items>{body}</items><numOfRows>2</numOfRows><pageNo>{page_no}</pageNo>"
        f"<totalCount>{total}</totalCount></body></response>"
    )


@respx.mock
def test_client_paginates_and_sends_params() -> None:
    route = respx.get(TRADE_URL).mock(
        side_effect=[
            httpx.Response(200, text=_page_xml(2, 1, 3)),
            httpx.Response(200, text=_page_xml(1, 2, 3)),
        ]
    )
    client = MolitClient("KEY", http=httpx.Client(), num_rows=2)
    rows = client.fetch_trades("11680", "202610")
    assert len(rows) == 3
    assert route.call_count == 2
    params = route.calls[1].request.url.params
    assert params["serviceKey"] == "KEY"
    assert params["LAWD_CD"] == "11680"
    assert params["DEAL_YMD"] == "202610"
    assert params["pageNo"] == "2"


@respx.mock
def test_client_fetch_month_combines_trade_and_rent() -> None:
    respx.get(TRADE_URL).mock(return_value=httpx.Response(200, text=fixture(
        "trade_11680_202610.xml")))
    respx.get(RENT_URL).mock(return_value=httpx.Response(200, text=fixture(
        "rent_11680_202610.xml")))
    rows = MolitClient("KEY", http=httpx.Client()).fetch_month("11680", "202610")
    assert sorted(r.record.deal_type for r in rows) == sorted(
        [DealType.SALE, DealType.SALE, DealType.JEONSE, DealType.MONTHLY]
    )


@respx.mock
def test_client_http_error() -> None:
    respx.get(TRADE_URL).mock(return_value=httpx.Response(500, text="oops"))
    with pytest.raises(MolitApiError, match="HTTP 500"):
        MolitClient("KEY", http=httpx.Client()).fetch_trades("11680", "202610")


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("래미안퍼스티지", "래미안 퍼스티지(반포)"),
        ("e편한세상 마포리버파크", "이편한세상마포리버파크"),
        ("e-편한세상마포리버파크", "이편한세상 마포리버파크 아파트"),
        ("GS Xi", "GS자이"),
    ],
)
def test_normalize_name_equivalents(a: str, b: str) -> None:
    assert normalize_name(a) == normalize_name(b)


def test_normalize_name_keeps_distinct_names() -> None:
    assert normalize_name("래미안대치팰리스") != normalize_name("래미안대치팰리스2")


def test_normalize_service_key() -> None:
    assert normalize_service_key("ab%2Bcd%2Fef%3D%3D") == "ab+cd/ef=="
    assert normalize_service_key("ab+cd/ef==") == "ab+cd/ef=="
    assert normalize_service_key('  "ab%2Bcd"  ') == "ab+cd"


@respx.mock
def test_client_decodes_encoding_key_before_sending() -> None:
    route = respx.get(TRADE_URL).mock(return_value=httpx.Response(200, text=fixture("empty.xml")))
    MolitClient("ab%2Bcd%3D%3D", http=httpx.Client()).fetch_trades("11680", "202610")
    assert route.calls[0].request.url.params["serviceKey"] == "ab+cd=="
    # 한 번만 인코딩되어 전송됨
    assert "serviceKey=ab%2Bcd%3D%3D" in str(route.calls[0].request.url)


@respx.mock
def test_client_403_key_error_has_hint() -> None:
    respx.get(TRADE_URL).mock(return_value=httpx.Response(403, text=fixture("error_gateway.xml")))
    with pytest.raises(MolitApiError, match="등록되지 않은 서비스키.*활용신청"):
        MolitClient("KEY", http=httpx.Client()).fetch_trades("11680", "202610")
