import json
from datetime import date
from typing import Any

import httpx
import pytest
import respx

from house_estate.config import AppConfig, Region
from house_estate.db import Repository, naver_batch_key
from house_estate.ingest import ingest_molit, ingest_naver
from house_estate.models import DealType, PriceSourceKind
from house_estate.sources.naver import (
    API_BASE,
    MAIN_PAGE_URL,
    NaverApiError,
    NaverLandClient,
    article_to_ask,
    crawl_region,
    parse_confirm_date,
    parse_deal_types,
    parse_floor,
    parse_price,
    select_regions,
)
from tests.conftest import FIXTURES
from tests.unit.test_db_ingest import FakeMolit

NAVER = FIXTURES / "naver"
TODAY = date(2026, 12, 2)
GANGNAM = Region(name="서울 강남구", lawd_cd="11680", tier=1)


def load(name: str) -> Any:
    return json.loads((NAVER / name).read_text(encoding="utf-8"))


def make_client() -> tuple[NaverLandClient, list[float]]:
    sleeps: list[float] = []
    return NaverLandClient(http=httpx.Client(), sleep=sleeps.append), sleeps


def mock_site() -> respx.Route:
    respx.get(MAIN_PAGE_URL).mock(
        return_value=httpx.Response(200, text=(NAVER / "main_page.html").read_text())
    )
    respx.get(f"{API_BASE}/regions/list", params={"cortarNo": "1168000000"}).mock(
        return_value=httpx.Response(200, json=load("regions_11680.json"))
    )
    respx.get(f"{API_BASE}/regions/complexes", params={"cortarNo": "1168010600"}).mock(
        return_value=httpx.Response(200, json=load("complexes_daechi.json"))
    )
    respx.get(f"{API_BASE}/regions/complexes", params={"cortarNo": "1168010300"}).mock(
        return_value=httpx.Response(200, json=load("complexes_gaepo.json"))
    )

    def articles(request: httpx.Request) -> httpx.Response:
        complex_no = request.url.path.rsplit("/", 1)[1]
        trade = request.url.params["tradeType"]
        page = request.url.params["page"]
        names = {
            ("1304", "A1", "1"): "articles_1304_A1_p1.json",
            ("1304", "A1", "2"): "articles_1304_A1_p2.json",
            ("8928", "A1", "1"): "articles_8928_A1.json",
            ("1304", "B2", "1"): "articles_1304_B2.json",
        }
        name = names.get((complex_no, trade, page))
        body = load(name) if name else {"isMoreData": False, "articleList": []}
        return httpx.Response(200, json=body)

    return respx.get(url__startswith=f"{API_BASE}/articles/complex/").mock(side_effect=articles)


# --- 값 해석 ----------------------------------------------------------------

@pytest.mark.parametrize(
    ("text", "expected"),
    [("32억", 320_000), ("6억 5,000", 65_000), ("9,500", 9_500), ("", None), (None, None),
     ("24억 5,000", 245_000)],
)
def test_parse_price(text: str | None, expected: int | None) -> None:
    assert parse_price(text) == expected


def test_parse_floor_and_date() -> None:
    assert parse_floor("12/25") == 12
    assert parse_floor("고/25") is None
    assert parse_floor("B1/20") is None
    assert parse_floor(None) is None
    assert parse_confirm_date("20261120", TODAY) == date(2026, 11, 20)
    assert parse_confirm_date("", TODAY) == TODAY
    assert parse_confirm_date("2026", TODAY) == TODAY


def test_article_to_ask_by_deal_type() -> None:
    kw: dict[str, Any] = {"lawd_cd": "11680", "dong": "대치동", "complex_name": "은마",
                          "today": TODAY}
    sale = article_to_ask({"articleNo": "1", "dealOrWarrantPrc": "24억 5,000", "area2": 76.79,
                           "floorInfo": "7/14", "articleConfirmYmd": "20261128"},
                          deal_type=DealType.SALE, **kw)
    assert sale is not None
    assert (sale.price, sale.deposit, sale.monthly_rent) == (245_000, None, None)
    assert (sale.area_m2, sale.floor, sale.checked_date) == (76.79, 7, date(2026, 11, 28))
    assert sale.ref == "네이버 매물 1"

    jeonse = article_to_ask({"dealOrWarrantPrc": "12억", "area2": 76.79},
                            deal_type=DealType.JEONSE, **kw)
    assert jeonse is not None and (jeonse.price, jeonse.deposit) == (None, 120_000)

    monthly = article_to_ask({"dealOrWarrantPrc": "1억", "rentPrc": 200, "area2": 76.79},
                             deal_type=DealType.MONTHLY, **kw)
    assert monthly is not None and (monthly.deposit, monthly.monthly_rent) == (10_000, 200)


@pytest.mark.parametrize(
    "article",
    [{"dealOrWarrantPrc": "", "area2": 76.79},  # 가격 없음
     {"dealOrWarrantPrc": "5억"},  # 전용면적 없음
     {"dealOrWarrantPrc": "5억", "area2": "76.79"}],  # 면적이 숫자가 아님
)
def test_article_to_ask_skips_bad_values(article: dict[str, Any]) -> None:
    assert article_to_ask(article, lawd_cd="11680", dong="대치동", complex_name="은마",
                          deal_type=DealType.SALE, today=TODAY) is None


def test_monthly_without_rent_is_skipped() -> None:
    assert article_to_ask({"dealOrWarrantPrc": "1억", "area2": 59.9}, lawd_cd="11680",
                          dong="대치동", complex_name="은마", deal_type=DealType.MONTHLY,
                          today=TODAY) is None


def test_parse_deal_types_and_select_regions() -> None:
    assert parse_deal_types("") == list(DealType)
    assert parse_deal_types("매매, jeonse") == [DealType.SALE, DealType.JEONSE]
    with pytest.raises(ValueError, match="임대"):
        parse_deal_types("임대")
    regions = [GANGNAM, Region(name="서울 서초구", lawd_cd="11650", tier=1)]
    assert select_regions(regions, "") == regions
    assert [r.name for r in select_regions(regions, "11650")] == ["서울 서초구"]
    assert [r.name for r in select_regions(regions, "서울 강남구")] == ["서울 강남구"]
    with pytest.raises(ValueError, match="없는구"):
        select_regions(regions, "없는구")


# --- 클라이언트 -------------------------------------------------------------

@respx.mock
def test_client_uses_token_and_paginates() -> None:
    route = mock_site()
    client, _ = make_client()
    articles = client.articles("1304", DealType.SALE)
    assert [a["articleNo"] for a in articles] == ["2512000001", "2512000002", "2512000003"]
    assert route.call_count == 2
    auth = route.calls[0].request.headers["Authorization"]
    assert auth == "Bearer eyJhbGciOiJIUzI1NiJ9.eyJpZCI6InRlc3QifQ.c2lnbmF0dXJl"
    assert route.calls[0].request.url.params["tradeType"] == "A1"


@respx.mock
def test_client_dongs_uses_district_code_and_keeps_only_dongs() -> None:
    mock_site()
    client, _ = make_client()
    assert [d["cortarName"] for d in client.dongs("11680")] == ["대치동", "개포동"]


@respx.mock
def test_client_retries_on_429() -> None:
    respx.get(MAIN_PAGE_URL).mock(
        return_value=httpx.Response(200, text=(NAVER / "main_page.html").read_text())
    )
    route = respx.get(f"{API_BASE}/regions/list").mock(
        side_effect=[httpx.Response(429), httpx.Response(200, json={"regionList": []})]
    )
    client, sleeps = make_client()
    assert client.dongs("11680") == []
    assert route.call_count == 2
    assert 5.0 in sleeps


@respx.mock
def test_client_gives_up_after_retries() -> None:
    respx.get(MAIN_PAGE_URL).mock(
        return_value=httpx.Response(200, text=(NAVER / "main_page.html").read_text())
    )
    respx.get(f"{API_BASE}/regions/list").mock(return_value=httpx.Response(429))
    client, _ = make_client()
    with pytest.raises(NaverApiError, match="재시도 3회"):
        client.dongs("11680")


@respx.mock
def test_client_errors() -> None:
    respx.get(MAIN_PAGE_URL).mock(return_value=httpx.Response(200, text="<html></html>"))
    client, _ = make_client()
    with pytest.raises(NaverApiError, match="토큰"):
        client.dongs("11680")

    respx.get(MAIN_PAGE_URL).mock(
        return_value=httpx.Response(200, text=(NAVER / "main_page.html").read_text())
    )
    respx.get(f"{API_BASE}/regions/list").mock(
        return_value=httpx.Response(200, json={"error": {"code": "E1", "message": "blocked"}})
    )
    client, _ = make_client()
    with pytest.raises(NaverApiError, match="E1: blocked"):
        client.dongs("11680")


@respx.mock
def test_client_waits_between_requests() -> None:
    mock_site()
    client, sleeps = make_client()
    client.dongs("11680")
    client.complexes("1168010600")
    # 메인 페이지 → 지역 목록 → 단지 목록: 첫 요청 뒤로는 매번 쉼
    assert len(sleeps) == 2
    assert all(0 < s <= 0.5 for s in sleeps)


# --- 지역 수집 --------------------------------------------------------------

@respx.mock
def test_crawl_region_picks_busiest_complexes() -> None:
    mock_site()
    client, _ = make_client()
    crawl = crawl_region(client, GANGNAM, [DealType.SALE], max_complexes=1, today=TODAY)
    # 매매 매물이 가장 많은 은마만 받음. 가격 없는 매물 1건은 제외
    assert crawl.complexes_crawled == 1
    assert {a.complex_name for a in crawl.asks} == {"은마"}
    assert sorted(a.price or 0 for a in crawl.asks) == [245_000, 250_000]
    assert crawl.skipped_articles == 1


@respx.mock
def test_crawl_region_respects_dong_filter() -> None:
    mock_site()
    client, _ = make_client()
    gaepo_only = Region(name="강남 개포", lawd_cd="11680", tier=1, dongs=["개포동"])
    crawl = crawl_region(client, gaepo_only, list(DealType), today=TODAY)
    # 개포동 단지는 매매 매물이 없고, 전세·월세 매물 목록은 비어 있음
    assert crawl.asks == []
    assert crawl.complexes_crawled == 2


@respx.mock
def test_crawl_region_continues_when_one_complex_fails() -> None:
    # respx 는 먼저 등록한 경로부터 맞춰 보므로 실패 경로를 먼저 등록
    respx.get(url__startswith=f"{API_BASE}/articles/complex/8928").mock(
        return_value=httpx.Response(500)
    )
    mock_site()
    client, _ = make_client()
    crawl = crawl_region(client, GANGNAM, [DealType.SALE], today=TODAY)
    assert {a.complex_name for a in crawl.asks} == {"은마"}
    assert len(crawl.errors) == 1 and "래미안대치팰리스" in crawl.errors[0]


# --- 수집 → 저장 ------------------------------------------------------------

@respx.mock
def test_ingest_naver_matches_molit_complexes_and_replaces(config: AppConfig) -> None:
    mock_site()
    repo = Repository(":memory:")
    ingest_molit(repo, FakeMolit(), ["11680"], ["202610"], log=lambda _: None)
    logs: list[str] = []
    client, _ = make_client()
    gangnam = config.region("서울 강남구")

    total = ingest_naver(repo, client, config, [gangnam], [DealType.SALE, DealType.MONTHLY],
                         today=TODAY, log=logs.append)
    assert total == 4  # 은마 매매 2 + 래미안대치팰리스 매매 1 + 은마 월세 1
    # 매매: 은마·래미안대치팰리스, 월세: 은마·개포래미안포레스트(매물 목록은 비어 있음)
    assert logs[0] == ("서울 강남구: 단지 4곳, 호가 4건 저장, 매칭률 100%, "
                       "가격·면적 오류로 제외 1건")

    asks = [r for r in repo.records(["11680"], DealType.SALE, date(2026, 1, 1))
            if r.source is PriceSourceKind.ASK]
    assert sorted(r.price or 0 for r in asks) == [245_000, 250_000, 330_000]
    assert len(repo.all_complexes()) == 2  # 새 단지가 생기지 않음

    # 다시 받아도 중복되지 않고, 네이버 호가 배치로 따로 저장됨
    client, _ = make_client()
    ingest_naver(repo, client, config, [gangnam], [DealType.SALE], today=TODAY,
                 log=logs.append)
    assert repo.has_run(naver_batch_key("서울 강남구"))
    asks = [r for r in repo.records(["11680"], DealType.SALE, date(2026, 1, 1))
            if r.source is PriceSourceKind.ASK]
    assert len(asks) == 3


@respx.mock
def test_ingest_naver_reports_unmatched(config: AppConfig) -> None:
    mock_site()
    repo = Repository(":memory:")  # 국토부 단지가 없어 모두 미매칭
    logs: list[str] = []
    client, _ = make_client()
    gangnam = config.region("서울 강남구")
    assert ingest_naver(repo, client, config, [gangnam], [DealType.SALE], today=TODAY,
                        log=logs.append) == 0
    assert "매칭률 0%" in logs[0] and "미매칭 단지 2곳" in logs[0]
    assert "  미매칭 은마 (11680 대치동)" in logs


def test_ingest_naver_keeps_old_asks_when_region_fails(config: AppConfig) -> None:
    repo = Repository(":memory:")
    ingest_molit(repo, FakeMolit(), ["11680"], ["202610"], log=lambda _: None)
    gangnam = config.region("서울 강남구")
    with respx.mock:
        mock_site()
        client, _ = make_client()
        ingest_naver(repo, client, config, [gangnam], [DealType.SALE], today=TODAY,
                     log=lambda _: None)

    logs: list[str] = []
    with respx.mock:
        respx.get(MAIN_PAGE_URL).mock(
            return_value=httpx.Response(200, text=(NAVER / "main_page.html").read_text())
        )
        respx.get(f"{API_BASE}/regions/list").mock(return_value=httpx.Response(403))
        client, _ = make_client()
        assert ingest_naver(repo, client, config, [gangnam], [DealType.SALE], today=TODAY,
                            log=logs.append) == 0
    assert logs == ["서울 강남구: 실패, 기존 호가 유지 (네이버 API HTTP 403 (/regions/list))"]
    asks = [r for r in repo.records(["11680"], DealType.SALE, date(2026, 1, 1))
            if r.source is PriceSourceKind.ASK]
    assert len(asks) == 3
