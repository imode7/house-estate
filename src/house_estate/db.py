"""SQLite 저장소."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

from .models import Complex, DealType, PriceRecord, PriceSourceKind
from .sources.base import SourceRow

SCHEMA = """
CREATE TABLE IF NOT EXISTS complexes (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    lawd_cd TEXT NOT NULL,
    dong TEXT NOT NULL DEFAULT '',
    jibun TEXT NOT NULL DEFAULT '',
    build_year INTEGER
);
CREATE INDEX IF NOT EXISTS idx_complexes_lawd ON complexes (lawd_cd);

CREATE TABLE IF NOT EXISTS price_records (
    id INTEGER PRIMARY KEY,
    complex_id TEXT NOT NULL REFERENCES complexes (id),
    lawd_cd TEXT NOT NULL,
    deal_type TEXT NOT NULL,
    source TEXT NOT NULL,
    area_m2 REAL NOT NULL,
    floor INTEGER,
    deal_date TEXT NOT NULL,
    price INTEGER,
    deposit INTEGER,
    monthly_rent INTEGER,
    batch_key TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_records_lookup ON price_records (lawd_cd, deal_type, deal_date);
CREATE INDEX IF NOT EXISTS idx_records_batch ON price_records (batch_key);

CREATE TABLE IF NOT EXISTS ingest_runs (
    batch_key TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    lawd_cd TEXT NOT NULL,
    year_month TEXT,
    record_count INTEGER NOT NULL,
    ran_at TEXT NOT NULL
);
"""


def molit_batch_key(lawd_cd: str, year_month: str) -> str:
    return f"molit:{lawd_cd}:{year_month}"


def ask_batch_key(lawd_cd: str) -> str:
    return f"ask:{lawd_cd}"


def naver_batch_key(region_name: str) -> str:
    # 손으로 넣은 CSV 호가(ask:)와 따로 저장해, 네이버를 다시 받아도 CSV 호가는 남깁니다
    return f"naver:{region_name}"


class Repository:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._conn:
            yield self._conn

    # --- 쓰기 -----------------------------------------------------------

    def replace_batch(
        self,
        batch_key: str,
        source: PriceSourceKind,
        lawd_cd: str,
        rows: Sequence[SourceRow],
        year_month: str | None = None,
    ) -> int:
        """같은 batch_key 의 기존 기록을 지우고 새로 넣습니다. 다시 수집해도 중복되지 않습니다."""
        with self._tx() as c:
            c.execute("DELETE FROM price_records WHERE batch_key = ?", (batch_key,))
            for row in rows:
                self._upsert_complex(c, row.complex)
            c.executemany(
                """INSERT INTO price_records (complex_id, lawd_cd, deal_type, source, area_m2,
                       floor, deal_date, price, deposit, monthly_rent, batch_key)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        r.record.complex_id,
                        r.complex.lawd_cd,
                        r.record.deal_type.value,
                        r.record.source.value,
                        r.record.area_m2,
                        r.record.floor,
                        r.record.deal_date.isoformat(),
                        r.record.price,
                        r.record.deposit,
                        r.record.monthly_rent,
                        batch_key,
                    )
                    for r in rows
                ],
            )
            c.execute(
                """INSERT OR REPLACE INTO ingest_runs
                       (batch_key, source, lawd_cd, year_month, record_count, ran_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    batch_key,
                    source.value,
                    lawd_cd,
                    year_month,
                    len(rows),
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
        return len(rows)

    @staticmethod
    def _upsert_complex(c: sqlite3.Connection, cx: Complex) -> None:
        # 국토부 데이터가 더 자세하므로 빈 값은 기존 값을 유지합니다
        c.execute(
            """INSERT INTO complexes (id, name, lawd_cd, dong, jibun, build_year)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT (id) DO UPDATE SET
                   name = excluded.name,
                   jibun = CASE WHEN excluded.jibun != '' THEN excluded.jibun ELSE jibun END,
                   build_year = COALESCE(excluded.build_year, build_year)""",
            (cx.id, cx.name, cx.lawd_cd, cx.dong, cx.jibun, cx.build_year),
        )

    # --- 읽기 -----------------------------------------------------------

    def has_run(self, batch_key: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM ingest_runs WHERE batch_key = ?", (batch_key,)
        ).fetchone()
        return row is not None

    def complexes(self, lawd_cds: Iterable[str]) -> dict[str, Complex]:
        codes = list(lawd_cds)
        if not codes:
            return {}
        marks = ",".join("?" * len(codes))
        rows = self._conn.execute(
            f"SELECT * FROM complexes WHERE lawd_cd IN ({marks})", codes
        ).fetchall()
        return {r["id"]: _complex(r) for r in rows}

    def all_complexes(self) -> list[Complex]:
        rows = self._conn.execute("SELECT * FROM complexes").fetchall()
        return [_complex(r) for r in rows]

    def find_complexes(self, lawd_cd: str, query: str, limit: int = 20) -> list[Complex]:
        rows = self._conn.execute(
            """SELECT * FROM complexes WHERE lawd_cd = ? AND name LIKE ?
               ORDER BY name LIMIT ?""",
            (lawd_cd, f"%{query}%", limit),
        ).fetchall()
        return [_complex(r) for r in rows]

    def records(
        self, lawd_cds: Iterable[str], deal_type: DealType, since: date
    ) -> list[PriceRecord]:
        codes = list(lawd_cds)
        if not codes:
            return []
        marks = ",".join("?" * len(codes))
        rows = self._conn.execute(
            f"""SELECT * FROM price_records
                WHERE lawd_cd IN ({marks}) AND deal_type = ? AND deal_date >= ?""",
            [*codes, deal_type.value, since.isoformat()],
        ).fetchall()
        return [
            PriceRecord(
                complex_id=r["complex_id"],
                deal_type=DealType(r["deal_type"]),
                source=PriceSourceKind(r["source"]),
                area_m2=r["area_m2"],
                floor=r["floor"],
                deal_date=date.fromisoformat(r["deal_date"]),
                price=r["price"],
                deposit=r["deposit"],
                monthly_rent=r["monthly_rent"],
            )
            for r in rows
        ]

    def ingest_summary(self) -> list[dict[str, object]]:
        rows = self._conn.execute(
            "SELECT * FROM ingest_runs ORDER BY lawd_cd, year_month"
        ).fetchall()
        return [dict(r) for r in rows]


def _complex(r: sqlite3.Row) -> Complex:
    return Complex(
        id=r["id"],
        name=r["name"],
        lawd_cd=r["lawd_cd"],
        dong=r["dong"],
        jibun=r["jibun"],
        build_year=r["build_year"],
    )
