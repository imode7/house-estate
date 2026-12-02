from pathlib import Path

import pytest

from house_estate.config import AppConfig

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def config() -> AppConfig:
    return AppConfig.model_validate(
        {
            "tiers": [
                {"tier": 1, "note": "최상급지", "regions": [
                    {"name": "서울 강남구", "lawd_cd": "11680"},
                    {"name": "서울 서초구", "lawd_cd": "11650"},
                ]},
                {"tier": 2, "regions": [{"name": "서울 마포구", "lawd_cd": "11440"}]},
            ],
            "rent_conversion_rate": 0.05,
            "lookback_months": 6,
        }
    )
