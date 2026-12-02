from pathlib import Path

import pytest
from pydantic import ValidationError

from house_estate.config import (
    DEFAULT_CONFIG_PATH,
    AppConfig,
    UnknownRegionError,
    load_config,
)


def test_default_config_file_is_valid() -> None:
    cfg = load_config(DEFAULT_CONFIG_PATH)
    assert cfg.regions[0].name == "서울 강남구"
    assert 0 < cfg.rent_conversion_rate < 1


def test_rank_and_pricier(config: AppConfig) -> None:
    assert config.rank_of("11680") == 1
    assert config.rank_of("11440") == 3
    assert [r.lawd_cd for r in config.pricier_than("11440")] == ["11680", "11650"]
    assert config.pricier_than("11680") == []
    with pytest.raises(UnknownRegionError):
        config.pricier_than("00000")


@pytest.mark.parametrize(
    ("yaml_text", "message"),
    [
        ("regions:\n  - {name: A, lawd_cd: '11680'}\n  - {name: B, lawd_cd: '11680'}\n",
         "중복된 지역 코드"),
        ("regions:\n  - {name: A, lawd_cd: '11680'}\n  - {name: A, lawd_cd: '11650'}\n",
         "중복된 지역 이름"),
        ("regions:\n  - {name: A, lawd_cd: '1168'}\n", "pattern"),
        ("regions: []\n", "at least 1"),
        ("regions:\n  - {name: A, lawd_cd: '11680'}\nrent_conversion_rate: 5\n", "less than 1"),
    ],
)
def test_invalid_config(tmp_path: Path, yaml_text: str, message: str) -> None:
    path = tmp_path / "regions.yaml"
    path.write_text(yaml_text, encoding="utf-8")
    with pytest.raises(ValidationError, match=message):
        load_config(path)
