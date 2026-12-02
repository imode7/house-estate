"""FastAPI 서버.

    uvicorn --factory house_estate.api:create_app --reload
"""

from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .config import AppConfig, UnknownRegionError, load_config, load_settings
from .db import Repository
from .models import Complex, SearchRequest, SearchResponse
from .search import ReferencePriceError, lookback_start, search

STATIC_DIR = Path(__file__).parent / "static"


class RegionOut(BaseModel):
    rank: int
    name: str
    lawd_cd: str


class RegionsOut(BaseModel):
    regions: list[RegionOut]
    rent_conversion_rate: float
    lookback_months: int


def create_app(
    config: AppConfig | None = None,
    repo: Repository | None = None,
    today: Callable[[], date] = date.today,
) -> FastAPI:
    if config is None or repo is None:
        settings = load_settings()
        config = config or load_config(settings.config_path)
        repo = repo or Repository(settings.db_path)

    app = FastAPI(title="아파트 가격 비교", version="0.1.0")
    app.state.config = config
    app.state.repo = repo
    app.state.today = today

    def get_config(request: Request) -> AppConfig:
        cfg: AppConfig = request.app.state.config
        return cfg

    def get_repo(request: Request) -> Repository:
        r: Repository = request.app.state.repo
        return r

    ConfigDep = Annotated[AppConfig, Depends(get_config)]
    RepoDep = Annotated[Repository, Depends(get_repo)]

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/regions", response_model=RegionsOut)
    def regions(cfg: ConfigDep) -> RegionsOut:
        return RegionsOut(
            regions=[
                RegionOut(rank=i, name=r.name, lawd_cd=r.lawd_cd)
                for i, r in enumerate(cfg.regions, start=1)
            ],
            rent_conversion_rate=cfg.rent_conversion_rate,
            lookback_months=cfg.lookback_months,
        )

    @app.get("/api/complexes", response_model=list[Complex])
    def complexes(
        cfg: ConfigDep,
        db: RepoDep,
        region: Annotated[str, Query(pattern=r"^\d{5}$")],
        q: Annotated[str, Query(max_length=50)] = "",
    ) -> list[Complex]:
        try:
            cfg.rank_of(region)
        except UnknownRegionError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        return db.find_complexes(region, q)

    @app.post("/api/search", response_model=SearchResponse)
    def do_search(req: SearchRequest, cfg: ConfigDep, db: RepoDep) -> SearchResponse:
        today_value: date = app.state.today()
        try:
            targets = cfg.pricier_than(req.region_lawd_cd)
        except UnknownRegionError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        codes = [r.lawd_cd for r in targets] + [req.region_lawd_cd]
        since = lookback_start(today_value, cfg.lookback_months)
        try:
            return search(
                req,
                cfg,
                db.complexes(codes),
                db.records(codes, req.deal_type, since),
                today=today_value,
            )
        except ReferencePriceError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app
