from datetime import date

import pytest

from house_estate.config import AppConfig
from house_estate.db import Repository, molit_batch_key
from house_estate.ingest import ingest_asks, ingest_molit, recent_months
from house_estate.models import DealType, PriceSourceKind
from house_estate.sources.base import SourceRow
from house_estate.sources.molit import parse_rent_xml, parse_trade_xml
from tests.conftest import FIXTURES


class FakeMolit:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def fetch_month(self, lawd_cd: str, year_month: str) -> list[SourceRow]:
        self.calls.append((lawd_cd, year_month))
        if (lawd_cd, year_month) != ("11680", "202610"):
            return []
        trade = (FIXTURES / "molit" / "trade_11680_202610.xml").read_text()
        rent = (FIXTURES / "molit" / "rent_11680_202610.xml").read_text()
        return parse_trade_xml(trade, lawd_cd).rows + parse_rent_xml(rent, lawd_cd).rows


@pytest.fixture
def repo() -> Repository:
    return Repository(":memory:")


def test_recent_months_crosses_year() -> None:
    assert recent_months(date(2026, 2, 10), 4) == ["202602", "202601", "202512", "202511"]


def test_ingest_molit_stores_and_is_idempotent(repo: Repository) -> None:
    src = FakeMolit()
    months = ["202612", "202611", "202610"]
    logs: list[str] = []
    assert ingest_molit(repo, src, ["11680"], months, log=logs.append) == 4
    assert ingest_molit(repo, src, ["11680"], months, log=logs.append) == 0
    # 최근 2개월은 다시 받고, 202610 은 이미 받았으니 건너뜀
    assert src.calls[3:] == [("11680", "202612"), ("11680", "202611")]
    sales = repo.records(["11680"], DealType.SALE, date(2026, 1, 1))
    assert sorted(r.price or 0 for r in sales) == [98_500, 345_000]
    assert repo.has_run(molit_batch_key("11680", "202610"))


def test_ingest_force_refetches_without_duplicates(repo: Repository) -> None:
    src = FakeMolit()
    ingest_molit(repo, src, ["11680"], ["202610"], log=lambda _: None)
    ingest_molit(repo, src, ["11680"], ["202610"], force=True, log=lambda _: None)
    assert len(repo.records(["11680"], DealType.SALE, date(2026, 1, 1))) == 2


def test_records_filters(repo: Repository) -> None:
    ingest_molit(repo, FakeMolit(), ["11680"], ["202610"], log=lambda _: None)
    assert repo.records(["11680"], DealType.JEONSE, date(2026, 10, 9)) == []
    assert len(repo.records(["11680"], DealType.JEONSE, date(2026, 10, 1))) == 1
    assert repo.records(["11650"], DealType.SALE, date(2026, 1, 1)) == []
    assert repo.records([], DealType.SALE, date(2026, 1, 1)) == []


def test_find_complexes(repo: Repository) -> None:
    ingest_molit(repo, FakeMolit(), ["11680"], ["202610"], log=lambda _: None)
    assert [c.name for c in repo.find_complexes("11680", "래미안")] == ["래미안대치팰리스"]
    assert len(repo.find_complexes("11680", "")) == 2


def test_ingest_asks_replaces_per_region(repo: Repository, config: AppConfig) -> None:
    ingest_molit(repo, FakeMolit(), ["11680"], ["202610"], log=lambda _: None)
    text = (FIXTURES / "asks" / "asks_sample.csv").read_text()
    total, messages = ingest_asks(repo, text, config)
    assert total == 3
    assert any("매칭률 75%" in m for m in messages)
    assert any("없는단지" in m for m in messages)
    # 다시 가져와도 중복되지 않음
    ingest_asks(repo, text, config)
    asks = [r for r in repo.records(["11680"], DealType.SALE, date(2026, 1, 1))
            if r.source is PriceSourceKind.ASK]
    assert len(asks) == 1
    # 호가가 국토부 단지에 붙어서 새 단지가 생기지 않음
    assert len(repo.all_complexes()) == 2
