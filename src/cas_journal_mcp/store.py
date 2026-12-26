"""SQLite-backed local journal store (zero pandas dependency).

Automatically builds and caches a local SQLite database from the bundled CSV
datasets (CAS 2025 final ranking, JCR 2024, Warning List 2025, CNKI domestic
rankings). Subsequent startups skip CSV parsing when the source fingerprint
matches, cutting cold start time to a few milliseconds.
"""

from __future__ import annotations

import csv
import hashlib
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

CSV_FILES = (
    "FQBJCR2025-UTF8.csv",
    "JCR2024-UTF8.csv",
    "GJQKYJMD2025.csv",
    "CNKI-journals-UTF8.csv",
)

SCHEMA_VERSION = "2"


def default_data_dir() -> Path:
    """Resolve the data directory containing CSV files."""
    env_dir = os.environ.get("CAS_JOURNAL_DATA_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()

    # Repo root layout: src/cas_journal_mcp/store.py -> ../../data
    repo_data = Path(__file__).resolve().parents[2] / "data"
    if repo_data.is_dir():
        return repo_data

    # Current working directory fallback
    cwd_data = Path.cwd() / "data"
    if cwd_data.is_dir():
        return cwd_data

    return repo_data


def default_cache_dir() -> Path:
    """Resolve the cache directory for SQLite databases."""
    env_dir = os.environ.get("CAS_JOURNAL_CACHE_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return Path.home() / ".cache" / "cas-journal-mcp"


def _normalize_issn(issn: str) -> str:
    return issn.strip().replace("-", "").replace(" ", "").lower()


def _parse_float(value: str | None) -> float | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_bool(value: str | None) -> int:
    if value is None:
        return 0
    return 1 if value.strip().lower() in ("true", "1", "yes", "是") else 0


def _compute_fingerprint(data_dir: Path) -> str:
    h = hashlib.sha256()
    h.update(f"schema={SCHEMA_VERSION}\n".encode("utf-8"))
    for name in CSV_FILES:
        path = data_dir / name
        if path.is_file():
            st = path.stat()
            h.update(f"{name}:{st.st_size}:{int(st.st_mtime)}\n".encode("utf-8"))
        else:
            h.update(f"{name}:missing\n".encode("utf-8"))
    return h.hexdigest()


class JournalStore:
    """SQLite-backed store for WoS/CAS/JCR and CNKI journal datasets."""

    def __init__(
        self,
        data_dir: Path | None = None,
        cache_dir: Path | None = None,
        in_memory: bool = False,
    ) -> None:
        self.data_dir = Path(data_dir) if data_dir else default_data_dir()
        self.cache_dir = Path(cache_dir) if cache_dir else default_cache_dir()
        self.db_path: Path | None = None

        if in_memory:
            self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        else:
            self._conn = self._open_disk_or_memory()

        self._conn.row_factory = sqlite3.Row
        self._ensure_loaded()

    def _open_disk_or_memory(self) -> sqlite3.Connection:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            db_path = self.cache_dir / "journals.db"
            conn = sqlite3.connect(str(db_path), check_same_thread=False)
            self.db_path = db_path
            return conn
        except OSError as exc:
            print(
                f"Warning: could not open cache DB in {self.cache_dir} ({exc}); "
                "falling back to in-memory SQLite.",
                file=sys.stderr,
            )
            return sqlite3.connect(":memory:", check_same_thread=False)

    def close(self) -> None:
        self._conn.close()

    def _ensure_loaded(self) -> None:
        fingerprint = _compute_fingerprint(self.data_dir)
        cur = self._conn.cursor()
        cur.execute(
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)"
        )
        row = cur.execute(
            "SELECT value FROM meta WHERE key = 'fingerprint'"
        ).fetchone()
        if row is not None and row["value"] == fingerprint:
            return

        self._rebuild_database(fingerprint)

    def _rebuild_database(self, fingerprint: str) -> None:
        cur = self._conn.cursor()
        cur.executescript(
            """
            DROP TABLE IF EXISTS wos_journals;
            DROP TABLE IF EXISTS wos_issns;
            DROP TABLE IF EXISTS cn_journals;
            DROP TABLE IF EXISTS cn_issns;

            CREATE TABLE wos_journals (
                key TEXT PRIMARY KEY,
                journal TEXT NOT NULL,
                year TEXT,
                issn_eissn TEXT,
                review TEXT,
                oa_index TEXT,
                open_access TEXT,
                wos TEXT,
                note TEXT,
                major_cat TEXT,
                major_rank TEXT,
                is_top INTEGER NOT NULL DEFAULT 0,
                sub1 TEXT, sub1_rank TEXT,
                sub2 TEXT, sub2_rank TEXT,
                sub3 TEXT, sub3_rank TEXT,
                sub4 TEXT, sub4_rank TEXT,
                sub5 TEXT, sub5_rank TEXT,
                sub6 TEXT, sub6_rank TEXT,
                if_2024_raw TEXT,
                if_2024_num REAL,
                if_quartile_2024 TEXT,
                if_rank_2024 TEXT,
                jcr_category TEXT,
                is_warning INTEGER NOT NULL DEFAULT 0,
                warning_reason TEXT DEFAULT ''
            );

            CREATE TABLE wos_issns (
                issn_norm TEXT NOT NULL,
                journal_key TEXT NOT NULL
            );

            CREATE TABLE cn_journals (
                key TEXT PRIMARY KEY,
                journal TEXT NOT NULL,
                issn TEXT,
                cn_code TEXT,
                publisher TEXT,
                frequency TEXT,
                language TEXT,
                founded TEXT,
                discipline TEXT,
                sub_discipline TEXT,
                if_composite REAL,
                if_comprehensive REAL,
                cscd_core INTEGER NOT NULL DEFAULT 0,
                cscd_extended INTEGER NOT NULL DEFAULT 0,
                pku_core INTEGER NOT NULL DEFAULT 0,
                cssci INTEGER NOT NULL DEFAULT 0,
                cssci_extended INTEGER NOT NULL DEFAULT 0,
                ami_authority INTEGER NOT NULL DEFAULT 0,
                ami_core INTEGER NOT NULL DEFAULT 0,
                ami_extended INTEGER NOT NULL DEFAULT 0,
                ami_archive INTEGER NOT NULL DEFAULT 0,
                sci_indexed INTEGER NOT NULL DEFAULT 0,
                ei_indexed INTEGER NOT NULL DEFAULT 0,
                cstpcd INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE cn_issns (
                issn_norm TEXT NOT NULL,
                journal_key TEXT NOT NULL
            );
            """
        )

        self._load_wos_tables(cur)
        self._load_cnki_tables(cur)

        cur.executescript(
            """
            CREATE INDEX idx_wos_issns ON wos_issns(issn_norm);
            CREATE INDEX idx_wos_major ON wos_journals(major_cat);
            CREATE INDEX idx_wos_top_if ON wos_journals(is_top, if_2024_num DESC);
            CREATE INDEX idx_cn_issns ON cn_issns(issn_norm);
            CREATE INDEX idx_cn_if ON cn_journals(if_composite DESC);
            """
        )

        cur.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('fingerprint', ?)",
            (fingerprint,),
        )
        self._conn.commit()

    def _load_wos_tables(self, cur: sqlite3.Cursor) -> None:
        cas_path = self.data_dir / "FQBJCR2025-UTF8.csv"
        jcr_path = self.data_dir / "JCR2024-UTF8.csv"
        warn_path = self.data_dir / "GJQKYJMD2025.csv"

        if not cas_path.is_file():
            print(
                f"Warning: CAS dataset not found at {cas_path}",
                file=sys.stderr,
            )
            return

        # 1. Load JCR 2024 lookup by lowercased journal name
        jcr_map: dict[str, tuple[str, float | None, str, str, str]] = {}
        if jcr_path.is_file():
            with jcr_path.open("r", encoding="utf-8-sig", newline="") as f:
                reader = csv.reader(f)
                next(reader, None)  # skip header
                for row in reader:
                    if len(row) < 7:
                        continue
                    key = row[0].strip().lower()
                    if key and key not in jcr_map:
                        jcr_map[key] = (
                            row[4].strip(),
                            _parse_float(row[4]),
                            row[5].strip(),
                            row[6].strip(),
                            row[3].strip(),
                        )

        # 2. Load 2025 warning list with actual warning reasons
        warn_map: dict[str, str] = {}
        if warn_path.is_file():
            with warn_path.open("r", encoding="utf-8-sig", newline="") as f:
                reader = csv.reader(f)
                next(reader, None)  # skip header
                for row in reader:
                    if not row:
                        continue
                    key = row[0].strip().lower()
                    reason = row[1].strip() if len(row) > 1 and row[1].strip() else "国际期刊预警名单(2025)"
                    if key:
                        warn_map[key] = reason

        # 3. Stream CAS 2025 CSV and insert into SQLite
        wos_rows: list[tuple[Any, ...]] = []
        issn_rows: list[tuple[str, str]] = []
        seen_keys: set[str] = set()

        with cas_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            next(reader, None)  # skip header
            for row in reader:
                if len(row) < 11:
                    continue
                # Pad short rows to 23 columns
                if len(row) < 23:
                    row = row + [""] * (23 - len(row))

                journal = row[0].strip()
                key = journal.lower()
                if not key or key in seen_keys:
                    continue
                seen_keys.add(key)

                jcr_info = jcr_map.get(key)
                if_raw = jcr_info[0] if jcr_info else ""
                if_num = jcr_info[1] if jcr_info else None
                if_q = jcr_info[2] if jcr_info else ""
                if_rank = jcr_info[3] if jcr_info else ""
                jcr_cat = jcr_info[4] if jcr_info else ""

                is_warn = 1 if key in warn_map else 0
                warn_reason = warn_map.get(key, "")
                is_top = 1 if row[10].strip() == "是" else 0

                wos_rows.append(
                    (
                        key,
                        journal,
                        row[1].strip(),
                        row[2].strip(),
                        row[3].strip(),
                        row[4].strip(),
                        row[5].strip(),
                        row[6].strip(),
                        row[7].strip(),
                        row[8].strip(),
                        row[9].strip(),
                        is_top,
                        row[11].strip(), row[12].strip(),
                        row[13].strip(), row[14].strip(),
                        row[15].strip(), row[16].strip(),
                        row[17].strip(), row[18].strip(),
                        row[19].strip(), row[20].strip(),
                        row[21].strip(), row[22].strip(),
                        if_raw,
                        if_num,
                        if_q,
                        if_rank,
                        jcr_cat,
                        is_warn,
                        warn_reason,
                    )
                )

                for part in row[2].split("/"):
                    norm = _normalize_issn(part)
                    if len(norm) > 4:
                        issn_rows.append((norm, key))

        cur.executemany(
            """
            INSERT INTO wos_journals VALUES (
                ?,?,?,?,?,?,?,?,?,?,?,?,
                ?,?,?,?,?,?,?,?,?,?,?,?,
                ?,?,?,?,?,?,?
            )
            """,
            wos_rows,
        )
        cur.executemany(
            "INSERT INTO wos_issns (issn_norm, journal_key) VALUES (?, ?)",
            issn_rows,
        )

    def _load_cnki_tables(self, cur: sqlite3.Cursor) -> None:
        cnki_path = self.data_dir / "CNKI-journals-UTF8.csv"
        if not cnki_path.is_file():
            return

        cn_rows: list[tuple[Any, ...]] = []
        issn_rows: list[tuple[str, str]] = []
        seen_keys: set[str] = set()

        with cnki_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                journal = (row.get("Journal") or "").strip()
                key = journal.lower()
                if not key or key in seen_keys:
                    continue
                seen_keys.add(key)

                founded_raw = (row.get("Founded") or "").strip()
                if founded_raw.endswith(".0"):
                    founded_raw = founded_raw[:-2]

                issn = (row.get("ISSN") or "").strip()
                cn_rows.append(
                    (
                        key,
                        journal,
                        issn,
                        (row.get("CN") or "").strip(),
                        (row.get("Publisher") or "").strip(),
                        (row.get("Frequency") or "").strip(),
                        (row.get("Language") or "").strip(),
                        founded_raw,
                        (row.get("Discipline") or "").strip(),
                        (row.get("SubDiscipline") or "").strip(),
                        _parse_float(row.get("IF_Composite")),
                        _parse_float(row.get("IF_Comprehensive")),
                        _parse_bool(row.get("CSCD_Core")),
                        _parse_bool(row.get("CSCD_Extended")),
                        _parse_bool(row.get("PKU_Core")),
                        _parse_bool(row.get("CSSCI")),
                        _parse_bool(row.get("CSSCI_Extended")),
                        _parse_bool(row.get("AMI_Authority")),
                        _parse_bool(row.get("AMI_Core")),
                        _parse_bool(row.get("AMI_Extended")),
                        _parse_bool(row.get("AMI_Archive")),
                        _parse_bool(row.get("SCI_Indexed")),
                        _parse_bool(row.get("EI_Indexed")),
                        _parse_bool(row.get("CSTPCD")),
                    )
                )

                for part in issn.split("/"):
                    norm = _normalize_issn(part)
                    if len(norm) > 4:
                        issn_rows.append((norm, key))

        cur.executemany(
            """
            INSERT INTO cn_journals VALUES (
                ?,?,?,?,?,?,?,?,?,?,?,?,
                ?,?,?,?,?,?,?,?,?,?,?,?
            )
            """,
            cn_rows,
        )
        cur.executemany(
            "INSERT INTO cn_issns (issn_norm, journal_key) VALUES (?, ?)",
            issn_rows,
        )

    # ── Query methods ────────────────────────────────────────────────

    def stats(self) -> dict[str, Any]:
        cur = self._conn.cursor()
        wos_count = cur.execute("SELECT COUNT(*) FROM wos_journals").fetchone()[0]
        wos_issn_count = cur.execute("SELECT COUNT(*) FROM wos_issns").fetchone()[0]
        warn_count = cur.execute(
            "SELECT COUNT(*) FROM wos_journals WHERE is_warning = 1"
        ).fetchone()[0]
        cn_count = cur.execute("SELECT COUNT(*) FROM cn_journals").fetchone()[0]
        cn_issn_count = cur.execute("SELECT COUNT(*) FROM cn_issns").fetchone()[0]
        return {
            "wos_journals": wos_count,
            "wos_issns": wos_issn_count,
            "warning_journals": warn_count,
            "cn_journals": cn_count,
            "cn_issns": cn_issn_count,
            "db_path": str(self.db_path) if self.db_path else ":memory:",
        }

    def search_wos(self, query: str, top_n: int = 5) -> list[dict[str, Any]]:
        q = query.strip().lower()
        if not q:
            return []

        cur = self._conn.cursor()
        exact = cur.execute(
            "SELECT * FROM wos_journals WHERE key = ?", (q,)
        ).fetchone()
        if exact is not None:
            return [dict(exact)]

        rows = cur.execute(
            """
            SELECT * FROM wos_journals
            WHERE key LIKE ? ESCAPE '\\'
            ORDER BY LENGTH(key) ASC, key ASC
            LIMIT ?
            """,
            (f"%{_escape_like(q)}%", max(1, top_n)),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_wos_by_issn(self, issn: str) -> dict[str, Any] | None:
        norm = _normalize_issn(issn)
        if not norm:
            return None
        row = self._conn.execute(
            """
            SELECT j.*
            FROM wos_issns i
            JOIN wos_journals j ON j.key = i.journal_key
            WHERE i.issn_norm = ?
            LIMIT 1
            """,
            (norm,),
        ).fetchone()
        return dict(row) if row is not None else None

    def get_top_wos(self, field: str = "", top_n: int = 10) -> list[dict[str, Any]]:
        q = field.strip().lower()
        limit = max(1, top_n)
        if q:
            like = f"%{_escape_like(q)}%"
            rows = self._conn.execute(
                """
                SELECT * FROM wos_journals
                WHERE (is_top = 1 OR major_rank LIKE '1%')
                  AND (
                    LOWER(major_cat) LIKE ? ESCAPE '\\'
                    OR LOWER(sub1) LIKE ? ESCAPE '\\'
                    OR LOWER(sub2) LIKE ? ESCAPE '\\'
                    OR LOWER(sub3) LIKE ? ESCAPE '\\'
                    OR LOWER(sub4) LIKE ? ESCAPE '\\'
                    OR LOWER(sub5) LIKE ? ESCAPE '\\'
                    OR LOWER(sub6) LIKE ? ESCAPE '\\'
                  )
                ORDER BY (if_2024_num IS NULL) ASC, if_2024_num DESC, journal ASC
                LIMIT ?
                """,
                (like, like, like, like, like, like, like, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT * FROM wos_journals
                WHERE is_top = 1 OR major_rank LIKE '1%'
                ORDER BY (if_2024_num IS NULL) ASC, if_2024_num DESC, journal ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def search_cn(self, query: str, top_n: int = 5) -> list[dict[str, Any]]:
        q = query.strip().lower()
        if not q:
            return []
        cur = self._conn.cursor()
        exact = cur.execute(
            "SELECT * FROM cn_journals WHERE key = ?", (q,)
        ).fetchone()
        if exact is not None:
            return [dict(exact)]

        rows = cur.execute(
            """
            SELECT * FROM cn_journals
            WHERE key LIKE ? ESCAPE '\\'
            ORDER BY LENGTH(key) ASC, key ASC
            LIMIT ?
            """,
            (f"%{_escape_like(q)}%", max(1, top_n)),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_cn_by_issn(self, issn: str) -> dict[str, Any] | None:
        norm = _normalize_issn(issn)
        if not norm:
            return None
        row = self._conn.execute(
            """
            SELECT j.*
            FROM cn_issns i
            JOIN cn_journals j ON j.key = i.journal_key
            WHERE i.issn_norm = ?
            LIMIT 1
            """,
            (norm,),
        ).fetchone()
        return dict(row) if row is not None else None

    def get_cn_core(
        self, field: str = "", system: str = "all", top_n: int = 20
    ) -> list[dict[str, Any]]:
        sys_clause_map = {
            "cscd": "cscd_core = 1",
            "pku": "pku_core = 1",
            "cssci": "cssci = 1",
            "ami": "(ami_core = 1 OR ami_authority = 1)",
            "all": (
                "(cscd_core = 1 OR pku_core = 1 OR cssci = 1 "
                "OR ami_core = 1 OR ami_authority = 1)"
            ),
        }
        sys_clause = sys_clause_map.get(system, sys_clause_map["all"])
        limit = max(1, top_n)
        q = field.strip().lower()

        if q:
            like = f"%{_escape_like(q)}%"
            rows = self._conn.execute(
                f"""
                SELECT * FROM cn_journals
                WHERE {sys_clause}
                  AND (
                    LOWER(discipline) LIKE ? ESCAPE '\\'
                    OR LOWER(sub_discipline) LIKE ? ESCAPE '\\'
                  )
                ORDER BY (if_composite IS NULL) ASC, if_composite DESC, journal ASC
                LIMIT ?
                """,
                (like, like, limit),
            ).fetchall()
            if not rows:
                rows = self._conn.execute(
                    f"""
                    SELECT * FROM cn_journals
                    WHERE {sys_clause}
                      AND LOWER(journal) LIKE ? ESCAPE '\\'
                    ORDER BY (if_composite IS NULL) ASC, if_composite DESC, journal ASC
                    LIMIT ?
                    """,
                    (like, limit),
                ).fetchall()
        else:
            rows = self._conn.execute(
                f"""
                SELECT * FROM cn_journals
                WHERE {sys_clause}
                ORDER BY (if_composite IS NULL) ASC, if_composite DESC, journal ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

        return [dict(r) for r in rows]


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
