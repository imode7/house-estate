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
    def __init__(self, lawd_cd: str) -> None:
        super().__init__(f"설정에 없는 지역입니다: {lawd_cd}")
        self.lawd_cd = lawd_cd


class Region(BaseModel):
    name: str = Field(min_length=1)
    lawd_cd: str = Field(pattern=r"^\d{5}$")


class AppConfig(BaseModel):
    """regions 는 비싼 지역부터 순서대로 적습니다."""

    regions: list[Region] = Field(min_length=1)
    rent_conversion_rate: float = Field(default=0.05, gt=0, lt=1)
    lookback_months: int = Field(default=6, ge=1, le=60)

    @field_validator("regions")
    @classmethod
    def _unique(cls, regions: list[Region]) -> list[Region]:
        codes = [r.lawd_cd for r in regions]
        dup_codes = {c for c in codes if codes.count(c) > 1}
        if dup_codes:
            raise ValueError(f"중복된 지역 코드: {sorted(dup_codes)}")
        names = [r.name for r in regions]
        dup_names = {n for n in names if names.count(n) > 1}
        if dup_names:
            raise ValueError(f"중복된 지역 이름: {sorted(dup_names)}")
        return regions

    def rank_of(self, lawd_cd: str) -> int:
        """1부터 시작하는 순위. 1이 가장 비싼 지역."""
        for i, region in enumerate(self.regions, start=1):
            if region.lawd_cd == lawd_cd:
                return i
        raise UnknownRegionError(lawd_cd)

    def region(self, lawd_cd: str) -> Region:
        return self.regions[self.rank_of(lawd_cd) - 1]

    def pricier_than(self, lawd_cd: str) -> list[Region]:
        """입력 지역보다 위(더 비싼 쪽)에 있는 지역들."""
        return self.regions[: self.rank_of(lawd_cd) - 1]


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
