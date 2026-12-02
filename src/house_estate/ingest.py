"""데이터 수집 CLI.

    # 설정된 모든 지역의 최근 6개월 국토부 실거래가 수집
    python -m house_estate.ingest molit --months 6

    # 사람이 확인한 호가 CSV 가져오기
    python -m house_estate.ingest asks data/asks.csv

    # 수집 현황
    python -m house_estate.ingest status
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path

from .config import AppConfig, load_config, load_settings
from .db import Repository, ask_batch_key, molit_batch_key
from .models import PriceSourceKind
from .sources.ask_csv import AskCsvError, build_ask_rows
from .sources.base import PriceSource, SourceRow
from .sources.molit import MolitApiError, MolitClient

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
    known = {r.lawd_cd for r in config.regions}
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
            codes = [c for c in args.regions.split(",") if c] or [r.lawd_cd for r in config.regions]
            months = recent_months(date.today(), args.months or config.lookback_months)
            total = ingest_molit(repo, MolitClient(settings.molit_api_key), codes, months,
                                 force=args.force)
            print(f"완료: {total}건 저장")
        elif args.command == "asks":
            text = args.csv_path.read_text(encoding="utf-8-sig")
            total, messages = ingest_asks(repo, text, config, allow_new=args.allow_new)
            for m in messages:
                print(m)
            print(f"완료: 호가 {total}건 저장")
        else:
            for run in repo.ingest_summary():
                print(f"{run['batch_key']}: {run['record_count']}건 ({run['ran_at']})")
    except (MolitApiError, AskCsvError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1
    finally:
        repo.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
