"""데이터 수집 CLI.

    # 설정된 모든 지역의 최근 6개월 국토부 실거래가 수집
    python -m house_estate.ingest molit --months 6

    # 사람이 확인한 호가 CSV 가져오기
    python -m house_estate.ingest asks data/asks.csv

    # 네이버 부동산 호가 수집 (비공식 내부 API, 개인 조회 용도)
    python -m house_estate.ingest naver --regions "서울 강남구" --deal-types sale

    # 수집 현황
    python -m house_estate.ingest status
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path

from .config import AppConfig, Region, load_config, load_settings
from .db import Repository, ask_batch_key, molit_batch_key, naver_batch_key
from .models import DealType, PriceSourceKind
from .sources.ask_csv import AskCsvError, build_ask_rows, match_ask_rows
from .sources.base import PriceSource, SourceRow
from .sources.molit import MolitApiError, MolitClient
from .sources.naver import (
    DEFAULT_MAX_COMPLEXES,
    NaverApiError,
    NaverLandClient,
    crawl_region,
    parse_deal_types,
    select_regions,
)

# 신고 기한이 계약 후 30일이라 최근 달은 늘 다시 받습니다
ALWAYS_REFRESH_MONTHS = 2


def recent_months(today: date, months: int) -> list[str]:
    """이번 달부터 거꾸로 months 개월의 YYYYMM 목록."""
    base = today.year * 12 + today.month - 1
    return [f"{(base - i) // 12:04d}{(base - i) % 12 + 1:02d}" for i in range(months)]


def ingest_molit(
    repo: Repository,
    source: PriceSource,
    lawd_cds: Sequence[str],
    months: Sequence[str],
    *,
    force: bool = False,
    log: Callable[[str], object] = print,
) -> int:
    total = 0
    refresh = set(months[:ALWAYS_REFRESH_MONTHS])
    for lawd in lawd_cds:
        for ym in months:
            key = molit_batch_key(lawd, ym)
            if not force and ym not in refresh and repo.has_run(key):
                continue
            rows = source.fetch_month(lawd, ym)
            count = repo.replace_batch(key, PriceSourceKind.MOLIT_DEAL, lawd, rows, ym)
            total += count
            log(f"{lawd} {ym}: {count}건")
    return total


def ingest_asks(
    repo: Repository, text: str, config: AppConfig, *, allow_new: bool = False
) -> tuple[int, list[str]]:
    """호가 CSV를 지역별로 통째로 교체합니다. (가져온 건수, 보고 메시지)"""
    result = build_ask_rows(text, repo.all_complexes(), allow_new=allow_new)
    known = set(config.lawd_codes())
    by_region: dict[str, list[SourceRow]] = {}
    messages = list(result.errors)
    for row in result.rows:
        if row.complex.lawd_cd not in known:
            cx = row.complex
            messages.append(f"설정에 없는 지역이라 건너뜀: {cx.name} ({cx.lawd_cd})")
            continue
        by_region.setdefault(row.complex.lawd_cd, []).append(row)

    total = 0
    for lawd, rows in by_region.items():
        total += repo.replace_batch(ask_batch_key(lawd), PriceSourceKind.ASK, lawd, rows)

    methods = ", ".join(f"{m.value} {n}" for m, n in sorted(result.methods.items()))
    messages.append(
        f"단지 매칭률 {result.match_rate:.0%} (매칭 {result.matched_count}건: {methods or '-'}, "
        f"미매칭 {len(result.unmatched)}건, 새 단지 {result.added_new}건)"
    )
    messages.extend(f"미매칭 {u}" for u in result.unmatched)
    return total, messages


def ingest_naver(
    repo: Repository,
    client: NaverLandClient,
    config: AppConfig,
    regions: Sequence[Region],
    deal_types: Sequence[DealType],
    *,
    max_complexes: int = DEFAULT_MAX_COMPLEXES,
    allow_new: bool = False,
    today: date,
    log: Callable[[str], object] = print,
) -> int:
    """지역마다 네이버 호가를 받아 국토부 단지와 짝지은 뒤 그 지역의 네이버 호가를 교체합니다.

    한 지역이 실패하면 그 지역의 기존 호가는 그대로 두고 다음 지역으로 넘어갑니다.
    """
    total = 0
    for region in regions:
        try:
            crawl = crawl_region(
                client, region, deal_types, max_complexes=max_complexes, today=today
            )
        except NaverApiError as e:
            log(f"{region.name}: 실패, 기존 호가 유지 ({e})")
            continue

        result = match_ask_rows(crawl.asks, repo.all_complexes(), allow_new=allow_new)
        rows: list[SourceRow] = []
        outside = 0
        for row in result.rows:
            area = config.area_of(row.complex.lawd_cd, row.complex.dong)
            if area is not None and area.name == region.name:
                rows.append(row)
            else:
                outside += 1
        count = repo.replace_batch(
            naver_batch_key(region.name), PriceSourceKind.ASK, region.lawd_cd, rows
        )
        total += count

        unmatched = sorted({u.split(": ", 1)[1] for u in result.unmatched})
        parts = [
            f"단지 {crawl.complexes_crawled}곳",
            f"호가 {count}건 저장",
            f"매칭률 {result.match_rate:.0%}",
        ]
        if unmatched:
            parts.append(f"미매칭 단지 {len(unmatched)}곳")
        if outside:
            parts.append(f"다른 지역 단지라 제외 {outside}건")
        if crawl.skipped_articles or result.errors:
            parts.append(f"가격·면적 오류로 제외 {crawl.skipped_articles + len(result.errors)}건")
        log(f"{region.name}: " + ", ".join(parts))
        for name in unmatched:
            log(f"  미매칭 {name}")
        for err in crawl.errors:
            log(f"  실패 {err}")
    return total


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="house_estate.ingest", description="가격 데이터 수집")
    sub = parser.add_subparsers(dest="command", required=True)

    p_molit = sub.add_parser("molit", help="국토부 실거래가 수집")
    p_molit.add_argument("--months", type=int, default=None, help="기본값: 설정의 lookback_months")
    p_molit.add_argument("--regions", default="", help="쉼표로 구분한 지역 코드 (기본: 전체)")
    p_molit.add_argument("--force", action="store_true", help="이미 받은 달도 다시 받기")

    p_asks = sub.add_parser("asks", help="호가 CSV 가져오기")
    p_asks.add_argument("csv_path", type=Path)
    p_asks.add_argument("--allow-new", action="store_true", help="짝 없는 단지를 새로 추가")

    p_naver = sub.add_parser("naver", help="네이버 부동산 호가 수집 (비공식 API, 개인 조회 용도)")
    p_naver.add_argument("--regions", default="",
                         help="쉼표로 구분한 지역 이름이나 코드 (기본: 전체)")
    p_naver.add_argument("--deal-types", default="",
                         help="sale,jeonse,monthly 또는 매매,전세,월세 (기본: 전부)")
    p_naver.add_argument("--max-complexes", type=int, default=DEFAULT_MAX_COMPLEXES,
                         help=f"지역·거래 유형마다 매물 많은 단지 몇 곳까지 (기본 "
                              f"{DEFAULT_MAX_COMPLEXES}, 0이면 전부)")
    p_naver.add_argument("--allow-new", action="store_true", help="짝 없는 단지를 새로 추가")

    sub.add_parser("status", help="수집 현황")

    args = parser.parse_args(argv)
    settings = load_settings()
    config = load_config(settings.config_path)
    repo = Repository(settings.db_path)

    try:
        if args.command == "molit":
            if not settings.molit_api_key:
                print("MOLIT_API_KEY 가 없습니다. .env 에 설정하세요 (.env.example 참고).",
                      file=sys.stderr)
                return 2
            codes = [c for c in args.regions.split(",") if c] or config.lawd_codes()
            months = recent_months(date.today(), args.months or config.lookback_months)
            total = ingest_molit(repo, MolitClient(settings.molit_api_key), codes, months,
                                 force=args.force)
            print(f"완료: {total}건 저장")
        elif args.command == "naver":
            regions = select_regions(config.regions, args.regions)
            deal_types = parse_deal_types(args.deal_types)
            total = ingest_naver(repo, NaverLandClient(), config, regions, deal_types,
                                 max_complexes=args.max_complexes, allow_new=args.allow_new,
                                 today=date.today())
            print(f"완료: 네이버 호가 {total}건 저장")
        elif args.command == "asks":
            text = args.csv_path.read_text(encoding="utf-8-sig")
            total, messages = ingest_asks(repo, text, config, allow_new=args.allow_new)
            for m in messages:
                print(m)
            print(f"완료: 호가 {total}건 저장")
        else:
            for run in repo.ingest_summary():
                print(f"{run['batch_key']}: {run['record_count']}건 ({run['ran_at']})")
    except (MolitApiError, AskCsvError, NaverApiError, ValueError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1
    finally:
        repo.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
