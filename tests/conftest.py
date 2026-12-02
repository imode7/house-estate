from pathlib import Path

import pytest

from house_estate.config import AppConfig, Region

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def config() -> AppConfig:
    return AppConfig(
        regions=[
            Region(name="서울 강남구", lawd_cd="11680"),
            Region(name="서울 서초구", lawd_cd="11650"),
            Region(name="서울 마포구", lawd_cd="11440"),
        ],
        rent_conversion_rate=0.05,
        lookback_months=6,
    )
