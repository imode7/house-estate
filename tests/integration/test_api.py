from datetime import date

import pytest
from fastapi.testclient import TestClient

from house_estate.api import create_app
from house_estate.config import AppConfig
from house_estate.db import Repository
from house_estate.ingest import ingest_asks, ingest_molit
from house_estate.sources.base import SourceRow
from house_estate.sources.molit import parse_rent_xml, parse_trade_xml
from tests.conftest import FIXTURES

MAPO_TRADE = """<response><header><resultCode>000</resultCode><resultMsg>OK</resultMsg></header>
<body><items><item><aptNm>마포래미안푸르지오</aptNm><buildYear>2014</buildYear>
<cdealType> </cdealType><dealAmount>200,000</dealAmount><dealDay>5</dealDay>
<dealMonth>10</dealMonth><dealYear>2026</dealYear><excluUseAr>84.59</excluUseAr><floor>10</floor>
<jibun>1</jibun><sggCd>11440</sggCd><umdNm>아현동</umdNm></item></items>
<numOfRows>10</numOfRows><pageNo>1</pageNo><totalCount>1</totalCount></body></response>"""


class FixtureSource:
    def fetch_month(self, lawd_cd: str, year_month: str) -> list[SourceRow]:
        if year_month != "202610":
            return []
        if lawd_cd == "11680":
            trade = (FIXTURES / "molit" / "trade_11680_202610.xml").read_text()
            rent = (FIXTURES / "molit" / "rent_11680_202610.xml").read_text()
            return parse_trade_xml(trade, lawd_cd).rows + parse_rent_xml(rent, lawd_cd).rows
        if lawd_cd == "11440":
            return parse_trade_xml(MAPO_TRADE, lawd_cd).rows
        return []


@pytest.fixture
def client(config: AppConfig) -> TestClient:
    repo = Repository(":memory:")
    ingest_molit(repo, FixtureSource(), ["11680", "11650", "11440"], ["202610"],
                 log=lambda _: None)
    ingest_asks(repo, (FIXTURES / "asks" / "asks_sample.csv").read_text(), config)
    return TestClient(create_app(config, repo, today=lambda: date(2026, 12, 2)))


def test_health_and_index(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}
    page = client.get("/")
    assert page.status_code == 200
    assert "아파트 가격 비교" in page.text


def test_regions(client: TestClient) -> None:
    data = client.get("/api/regions").json()
    assert [t["tier"] for t in data["tiers"]] == [1, 2]
    assert [r["name"] for r in data["tiers"][0]["regions"]] == ["서울 강남구", "서울 서초구"]
    assert data["rent_conversion_rate"] == 0.05


def test_complexes(client: TestClient) -> None:
    res = client.get("/api/complexes", params={"region": "서울 마포구", "q": "마포"})
    assert [c["name"] for c in res.json()] == ["마포래미안푸르지오"]
    assert client.get("/api/complexes", params={"region": "없는구"}).status_code == 404
    assert client.get("/api/complexes", params={"region": ""}).status_code == 422


def test_search_sale_prefers_ask(client: TestClient) -> None:
    res = client.post("/api/search", json={"region": "서울 마포구", "deal_type": "sale",
                                           "price": 340_000})
    assert res.status_code == 200
    data = res.json()
    assert [r["name"] for r in data["target_regions"]] == ["서울 강남구", "서울 서초구"]
    names = [(r["complex"]["name"], r["representative"]["source"], r["representative"]["amount"])
             for r in data["results"]]
    # 래미안대치팰리스: 실거래 34.5억이지만 호가 33억이 대표 → 포함
    assert names == [("래미안대치팰리스", "ask", 330_000), ("은마", "molit_deal", 98_500)]
    assert data["results"][0]["reference"]["amount"] == 345_000


def test_search_monthly(client: TestClient) -> None:
    # 입력: 1억 + 월 300 → 82,000. 은마 호가 1억 + 월 200 → 58,000
    res = client.post("/api/search", json={"region": "서울 마포구", "deal_type": "monthly",
                                           "deposit": 10_000, "monthly_rent": 300})
    data = res.json()
    assert data["input_amount"] == 82_000
    assert [(r["complex"]["name"], r["representative"]["amount"]) for r in data["results"]] == [
        ("은마", 58_000)
    ]


def test_search_with_reference_complex(client: TestClient) -> None:
    mapo = client.get("/api/complexes", params={"region": "서울 마포구"}).json()[0]
    res = client.post("/api/search", json={"region": "서울 마포구", "deal_type": "sale",
                                           "complex_id": mapo["id"]})
    data = res.json()
    assert data["input_amount"] == 200_000
    assert [r["complex"]["name"] for r in data["results"]] == ["은마"]


def test_search_errors(client: TestClient) -> None:
    assert client.post("/api/search", json={"region": "서울 마포구",
                                            "deal_type": "sale"}).status_code == 422
    assert client.post("/api/search", json={"region": "없는구", "deal_type": "sale",
                                            "price": 1}).status_code == 404
    res = client.post("/api/search", json={"region": "서울 마포구", "deal_type": "jeonse",
                                           "complex_id": "11440|아현동|마포래미안푸르지오"})
    assert res.status_code == 422
    assert "가격이 없습니다" in res.json()["detail"]
