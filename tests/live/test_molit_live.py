"""실제 국토부 API 호출 확인. .env 의 MOLIT_API_KEY 를 읽어 수동으로 실행합니다.

    pytest -m live -rs
"""

import pytest

from house_estate.config import load_settings
from house_estate.ingest import recent_months
from house_estate.sources.molit import MolitClient

pytestmark = pytest.mark.live


@pytest.fixture
def client() -> MolitClient:
    key = load_settings().molit_api_key
    if not key:
        pytest.skip("MOLIT_API_KEY 가 없습니다. .env 에 설정하세요")
    return MolitClient(key)


def _last_full_month() -> str:
    from datetime import date

    return recent_months(date.today(), 3)[2]  # 신고 지연을 감안해 두 달 전


def test_live_trade_schema(client: MolitClient) -> None:
    rows = client.fetch_trades("11680", _last_full_month())
    assert rows, "강남구 매매가 한 건도 없으면 API나 파라미터가 바뀌었을 수 있습니다"
    assert all(r.record.price and r.record.price > 0 for r in rows)


def test_live_rent_schema(client: MolitClient) -> None:
    rows = client.fetch_rents("11680", _last_full_month())
    assert rows
    assert any(r.record.monthly_rent for r in rows)
    assert any(not r.record.monthly_rent for r in rows)
