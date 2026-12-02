"""설정 파일(regions.yaml)과 환경변수 로드."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "regions.yaml"
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "house_estate.sqlite3"


class UnknownRegionError(LookupError):
    def __init__(self, name: str) -> None:
        super().__init__(f"설정에 없는 지역입니다: {name}")
        self.name = name


class RegionEntry(BaseModel):
    """설정 파일에 적는 지역 하나. dongs 를 주면 그 법정동만 이 지역에 속합니다."""

    name: str = Field(min_length=1)
    lawd_cd: str = Field(pattern=r"^\d{5}$")
    dongs: list[str] = Field(default_factory=list)


class Region(RegionEntry):
    tier: int

    def contains(self, lawd_cd: str, dong: str) -> bool:
        if lawd_cd != self.lawd_cd:
            return False
        return not self.dongs or dong.strip() in self.dongs


class Tier(BaseModel):
    tier: int = Field(ge=1)
    note: str = ""
    regions: list[RegionEntry] = Field(default_factory=list)


class AppConfig(BaseModel):
    """tiers 는 급지 목록입니다. 숫자가 작을수록 비싼 급지입니다.

    검색 대상은 입력 지역과 같은 급지이거나 더 비싼 급지인 지역들입니다 (입력 지역 자신은 제외).
    """

    tiers: list[Tier] = Field(min_length=1)
    rent_conversion_rate: float = Field(default=0.05, gt=0, lt=1)
    lookback_months: int = Field(default=6, ge=1, le=60)

    @field_validator("tiers")
    @classmethod
    def _validate(cls, tiers: list[Tier]) -> list[Tier]:
        numbers = [t.tier for t in tiers]
        if len(set(numbers)) != len(numbers):
            dup_tiers = sorted({n for n in numbers if numbers.count(n) > 1})
            raise ValueError(f"중복된 급지: {dup_tiers}")
        entries = [e for t in tiers for e in t.regions]
        if not entries:
            raise ValueError("지역이 하나도 없습니다")
        names = [e.name for e in entries]
        dup_names = {n for n in names if names.count(n) > 1}
        if dup_names:
            raise ValueError(f"중복된 지역 이름: {sorted(dup_names)}")

        by_code: dict[str, list[RegionEntry]] = {}
        for e in entries:
            by_code.setdefault(e.lawd_cd, []).append(e)
        for code, group in by_code.items():
            if len(group) == 1:
                continue
            if any(not e.dongs for e in group):
                raise ValueError(
                    f"중복된 지역 코드: {code}. 한 구를 나누려면 모든 항목에 dongs 를 적으세요"
                )
            dongs = [d for e in group for d in e.dongs]
            dup_dongs = {d for d in dongs if dongs.count(d) > 1}
            if dup_dongs:
                raise ValueError(f"{code} 에서 두 지역에 속한 법정동: {sorted(dup_dongs)}")
        return sorted(tiers, key=lambda t: t.tier)

    @property
    def regions(self) -> list[Region]:
        """비싼 급지부터, 설정 파일에 적은 순서대로."""
        return [
            Region(tier=t.tier, **e.model_dump()) for t in self.tiers for e in t.regions
        ]

    def tier_note(self, tier: int) -> str:
        return next((t.note for t in self.tiers if t.tier == tier), "")

    def region(self, name: str) -> Region:
        for r in self.regions:
            if r.name == name:
                return r
        raise UnknownRegionError(name)

    def area_of(self, lawd_cd: str, dong: str) -> Region | None:
        """단지가 속한 지역. 설정에 없으면 None."""
        return next((r for r in self.regions if r.contains(lawd_cd, dong)), None)

    def comparison_targets(self, name: str) -> list[Region]:
        """입력 지역과 같은 급지이거나 더 비싼 급지인 다른 지역들."""
        me = self.region(name)
        return [r for r in self.regions if r.tier <= me.tier and r.name != me.name]

    def lawd_codes(self) -> list[str]:
        """수집할 시군구 코드 (중복 제거, 설정 순서 유지)."""
        return list(dict.fromkeys(r.lawd_cd for r in self.regions))


def load_config(path: Path | str | None = None) -> AppConfig:
    config_path = Path(path or os.environ.get("HOUSE_ESTATE_CONFIG") or DEFAULT_CONFIG_PATH)
    with config_path.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return AppConfig.model_validate(raw)


@dataclass(frozen=True)
class Settings:
    config_path: Path
    db_path: Path
    molit_api_key: str | None


def load_dotenv(path: Path = PROJECT_ROOT / ".env") -> None:
    """의존성 없이 .env 를 읽습니다. 이미 설정된 환경변수는 덮어쓰지 않습니다."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        if value:
            os.environ.setdefault(key.strip(), value)


def load_settings() -> Settings:
    load_dotenv()
    return Settings(
        config_path=Path(os.environ.get("HOUSE_ESTATE_CONFIG") or DEFAULT_CONFIG_PATH),
        db_path=Path(os.environ.get("HOUSE_ESTATE_DB") or DEFAULT_DB_PATH),
        molit_api_key=os.environ.get("MOLIT_API_KEY") or None,
    )
