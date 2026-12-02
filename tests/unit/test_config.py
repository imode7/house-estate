from pathlib import Path

import pytest
from pydantic import ValidationError

from house_estate.config import (
    DEFAULT_CONFIG_PATH,
    AppConfig,
    UnknownRegionError,
    load_config,
)


def test_default_config_file_matches_tier_table() -> None:
    cfg = load_config(DEFAULT_CONFIG_PATH)
    tiers = {t.tier: [r.name for r in t.regions] for t in cfg.tiers}
    assert sorted(tiers) == [1, 2, 3, 4, 5]
    assert tiers[1] == ["서울 강남구", "서울 서초구", "서울 용산구", "서울 송파구", "과천시"]
    assert "성남 분당구" in tiers[2]
    assert cfg.region("서울 은평구(녹번 아래)").tier == 4
    assert cfg.region("서울 은평구(녹번 위)").tier == 5
    assert cfg.region("서울 관악구").tier == 4
    # 서울 25개 구와 경기 10개 시·구 (은평은 한 코드)
    codes = cfg.lawd_codes()
    assert len(codes) == len(set(codes)) == 35
    assert 0 < cfg.rent_conversion_rate < 1


def test_default_config_eunpyeong_split_covers_all_legal_dongs() -> None:
    cfg = load_config(DEFAULT_CONFIG_PATH)
    dongs = cfg.region("서울 은평구(녹번 아래)").dongs + cfg.region("서울 은평구(녹번 위)").dongs
    assert sorted(dongs) == sorted([
        "녹번동", "응암동", "역촌동", "신사동", "증산동", "수색동",
        "불광동", "갈현동", "구산동", "대조동", "진관동",
    ])


def test_targets_and_area_lookup(config: AppConfig) -> None:
    assert [r.name for r in config.comparison_targets("서울 마포구")] == [
        "서울 강남구", "서울 서초구"
    ]
    assert [r.name for r in config.comparison_targets("서울 강남구")] == ["서울 서초구"]
    area = config.area_of("11680", "대치동")
    assert area is not None and area.tier == 1
    assert config.area_of("99999", "") is None
    assert config.tier_note(1) == "최상급지"
    with pytest.raises(UnknownRegionError):
        config.comparison_targets("없는구")


def _yaml(regions_by_tier: str) -> str:
    return f"tiers:\n{regions_by_tier}"


@pytest.mark.parametrize(
    ("yaml_text", "message"),
    [
        (_yaml("  - tier: 1\n    regions: [{name: A, lawd_cd: '11680'}]\n"
               "  - tier: 1\n    regions: [{name: B, lawd_cd: '11650'}]\n"), "중복된 급지"),
        (_yaml("  - tier: 1\n    regions: [{name: A, lawd_cd: '11680'}, "
               "{name: A, lawd_cd: '11650'}]\n"), "중복된 지역 이름"),
        (_yaml("  - tier: 1\n    regions: [{name: A, lawd_cd: '11680'}, "
               "{name: B, lawd_cd: '11680'}]\n"), "중복된 지역 코드"),
        (_yaml("  - tier: 1\n    regions: [{name: A, lawd_cd: '11680', dongs: [x]}, "
               "{name: B, lawd_cd: '11680', dongs: [x, y]}]\n"), "두 지역에 속한 법정동"),
        (_yaml("  - tier: 1\n    regions: [{name: A, lawd_cd: '1168'}]\n"), "pattern"),
        (_yaml("  - tier: 1\n    regions: []\n"), "지역이 하나도 없습니다"),
        ("tiers: []\n", "at least 1"),
        (_yaml("  - tier: 1\n    regions: [{name: A, lawd_cd: '11680'}]\n")
         + "rent_conversion_rate: 5\n", "less than 1"),
    ],
)
def test_invalid_config(tmp_path: Path, yaml_text: str, message: str) -> None:
    path = tmp_path / "regions.yaml"
    path.write_text(yaml_text, encoding="utf-8")
    with pytest.raises(ValidationError, match=message):
        load_config(path)


def test_tiers_are_sorted(tmp_path: Path) -> None:
    path = tmp_path / "regions.yaml"
    path.write_text(_yaml("  - tier: 2\n    regions: [{name: B, lawd_cd: '11650'}]\n"
                          "  - tier: 1\n    regions: [{name: A, lawd_cd: '11680'}]\n"),
                    encoding="utf-8")
    assert [r.name for r in load_config(path).regions] == ["A", "B"]
