"""Optional EasyScholar Open API client with local SQLite TTL caching.

Connects to https://www.easyscholar.cc/open/getPublicationRank when
`EASYSCHOLAR_SECRET_KEY` is configured, caches responses locally (default
30 days) to conserve daily free quota and avoid 429 rate limits, and degrades
gracefully on HTTP 402/429/network errors.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cas_journal_mcp.store import default_cache_dir

EASYSCHOLAR_ENDPOINT = "https://www.easyscholar.cc/open/getPublicationRank"

# Human-readable labels for common EasyScholar officialRank keys
RANK_LABELS: dict[str, str] = {
    "sciif": "JCR IF",
    "sciif5": "5-Year IF",
    "sci": "JCR 分区",
    "jci": "JCI",
    "sciUp": "中科院/新锐大类分区",
    "sciUpSmall": "中科院/新锐小类分区",
    "sciUpTop": "中科院/新锐 Top",
    "sciBase": "中科院基础版",
    "sciwarn": "国际期刊预警",
    "ccf": "CCF 分级",
    "cscd": "CSCD",
    "pku": "北大核心",
    "cssci": "CSSCI",
    "ami": "AMI",
    "ei": "EI",
    "abdc": "ABDC",
    "ajg": "AJG/ABS",
    "ft50": "FT50",
    "utd24": "UTD24",
    "ssci": "SSCI",
    "ahci": "AHCI",
    "esci": "ESCI",
    "scie": "SCIE",
    "zhongguokejihexin": "中国科技核心",
}


@dataclass
class EasyScholarResult:
    """Structured result from EasyScholar lookup."""

    ok: bool
    status: str  # "ok", "cached", "unconfigured", "not_found", "quota_exceeded", "rate_limited", "error"
    journal: str
    official_rank: dict[str, Any]
    custom_rank: list[dict[str, Any]]
    message: str = ""
    fetched_at: float | None = None
    from_cache: bool = False


class EasyScholarClient:
    """EasyScholar Open API client backed by a local SQLite TTL cache."""

    def __init__(
        self,
        secret_key: str | None = None,
        cache_dir: Path | None = None,
        ttl_days: int | None = None,
        timeout_seconds: float = 10.0,
        endpoint: str = EASYSCHOLAR_ENDPOINT,
        in_memory_cache: bool = False,
    ) -> None:
        self.secret_key = (
            secret_key
            if secret_key is not None
            else os.environ.get("EASYSCHOLAR_SECRET_KEY", "").strip()
        )
        if ttl_days is not None:
            self.ttl_days = ttl_days
        else:
            raw_ttl = os.environ.get("EASYSCHOLAR_CACHE_TTL_DAYS", "30").strip()
            try:
                self.ttl_days = max(1, int(raw_ttl))
            except ValueError:
                self.ttl_days = 30

        self.timeout_seconds = timeout_seconds
        self.endpoint = endpoint
        self.cache_dir = Path(cache_dir) if cache_dir else default_cache_dir()
        self.cache_path: Path | None = None

        if in_memory_cache:
            self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        else:
            self._conn = self._open_cache_db()
        self._init_cache_table()

    @property
    def is_configured(self) -> bool:
        return bool(self.secret_key)

    def _open_cache_db(self) -> sqlite3.Connection:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            path = self.cache_dir / "easyscholar_cache.db"
            conn = sqlite3.connect(str(path), check_same_thread=False)
            self.cache_path = path
            return conn
        except OSError as exc:
            print(
                f"Warning: could not open EasyScholar cache DB ({exc}); "
                "using in-memory cache.",
                file=sys.stderr,
            )
            return sqlite3.connect(":memory:", check_same_thread=False)

    def _init_cache_table(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS rank_cache (
                query_key TEXT PRIMARY KEY,
                journal TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                fetched_at REAL NOT NULL
            )
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def cache_stats(self) -> dict[str, Any]:
        count = self._conn.execute("SELECT COUNT(*) FROM rank_cache").fetchone()[0]
        return {
            "configured": self.is_configured,
            "cached_entries": count,
            "ttl_days": self.ttl_days,
            "cache_path": str(self.cache_path) if self.cache_path else ":memory:",
        }

    def _read_cache(self, query_key: str) -> tuple[dict[str, Any], float] | None:
        row = self._conn.execute(
            "SELECT payload_json, fetched_at FROM rank_cache WHERE query_key = ?",
            (query_key,),
        ).fetchone()
        if row is None:
            return None
        payload_json, fetched_at = row
        age_seconds = time.time() - float(fetched_at)
        if age_seconds > self.ttl_days * 86400:
            return None
        try:
            return json.loads(payload_json), float(fetched_at)
        except json.JSONDecodeError:
            return None

    def _write_cache(self, query_key: str, journal: str, payload: dict[str, Any]) -> float:
        now = time.time()
        self._conn.execute(
            """
            INSERT OR REPLACE INTO rank_cache (query_key, journal, payload_json, fetched_at)
            VALUES (?, ?, ?, ?)
            """,
            (query_key, journal, json.dumps(payload, ensure_ascii=False), now),
        )
        self._conn.commit()
        return now

    def query(self, publication_name: str, force_refresh: bool = False) -> EasyScholarResult:
        """Query EasyScholar for a journal name with local TTL caching."""
        name = publication_name.strip()
        if not name:
            return EasyScholarResult(
                ok=False,
                status="error",
                journal="",
                official_rank={},
                custom_rank=[],
                message="期刊名称不能为空。",
            )

        if not self.is_configured:
            return EasyScholarResult(
                ok=False,
                status="unconfigured",
                journal=name,
                official_rank={},
                custom_rank=[],
                message=(
                    "未配置 EASYSCHOLAR_SECRET_KEY 环境变量。"
                    "请前往 https://www.easyscholar.cc/ 登录后在「用户中心 → 开放接口」获取密钥并配置。"
                ),
            )

        query_key = name.lower()
        if not force_refresh:
            cached = self._read_cache(query_key)
            if cached is not None:
                payload, fetched_at = cached
                return self._build_result(name, payload, fetched_at=fetched_at, from_cache=True)

        params = urllib.parse.urlencode(
            {"secretKey": self.secret_key, "publicationName": name}
        )
        url = f"{self.endpoint}?{params}"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "cas-journal-mcp/0.2.0",
                "Accept": "application/json",
            },
        )

        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                raw_body = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code == 402:
                return EasyScholarResult(
                    ok=False,
                    status="quota_exceeded",
                    journal=name,
                    official_rank={},
                    custom_rank=[],
                    message="EasyScholar API 额度已用尽 (HTTP 402)，已自动回退本地数据。",
                )
            if exc.code == 429:
                return EasyScholarResult(
                    ok=False,
                    status="rate_limited",
                    journal=name,
                    official_rank={},
                    custom_rank=[],
                    message="EasyScholar API 触发频率限制 (HTTP 429)，请稍后重试。",
                )
            return EasyScholarResult(
                ok=False,
                status="error",
                journal=name,
                official_rank={},
                custom_rank=[],
                message=f"EasyScholar API 请求失败 (HTTP {exc.code})。",
            )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return EasyScholarResult(
                ok=False,
                status="error",
                journal=name,
                official_rank={},
                custom_rank=[],
                message=f"EasyScholar API 网络连接失败: {exc}",
            )

        try:
            payload = json.loads(raw_body)
        except json.JSONDecodeError:
            return EasyScholarResult(
                ok=False,
                status="error",
                journal=name,
                official_rank={},
                custom_rank=[],
                message="EasyScholar 返回了无法解析的响应内容。",
            )

        code = payload.get("code")
        if code != 200:
            msg = str(payload.get("msg") or "未知错误")
            return EasyScholarResult(
                ok=False,
                status="error",
                journal=name,
                official_rank={},
                custom_rank=[],
                message=f"EasyScholar 返回错误 (code={code}): {msg}",
            )

        data = payload.get("data") or {}
        official_all = (data.get("officialRank") or {}).get("all") or {}
        custom_info = (data.get("customRank") or {}).get("rankInfo") or []
        if not official_all and not custom_info:
            return EasyScholarResult(
                ok=False,
                status="not_found",
                journal=name,
                official_rank={},
                custom_rank=[],
                message=f"EasyScholar 未收录期刊 '{name}'（建议使用完整英文或中文官方刊名）。",
            )

        fetched_at = self._write_cache(query_key, name, payload)
        return self._build_result(name, payload, fetched_at=fetched_at, from_cache=False)

    @staticmethod
    def _build_result(
        name: str,
        payload: dict[str, Any],
        fetched_at: float,
        from_cache: bool,
    ) -> EasyScholarResult:
        data = payload.get("data") or {}
        official_all = (data.get("officialRank") or {}).get("all") or {}
        custom_info = (data.get("customRank") or {}).get("rankInfo") or []
        return EasyScholarResult(
            ok=True,
            status="cached" if from_cache else "ok",
            journal=name,
            official_rank=official_all if isinstance(official_all, dict) else {},
            custom_rank=custom_info if isinstance(custom_info, list) else [],
            fetched_at=fetched_at,
            from_cache=from_cache,
        )


def format_easyscholar_result(res: EasyScholarResult) -> str:
    """Format an EasyScholarResult into readable multi-line text."""
    if not res.ok:
        return f"[EasyScholar] {res.message}"

    source_tag = "本地缓存" if res.from_cache else "实时查询"
    lines = [f"[EasyScholar · {source_tag}] {res.journal}"]

    if res.official_rank:
        # Display known keys in priority order first, then any extra keys
        seen: set[str] = set()
        for key, label in RANK_LABELS.items():
            val = res.official_rank.get(key)
            if val is not None and str(val).strip() != "":
                lines.append(f"   {label}: {val}")
                seen.add(key)
        for key, val in res.official_rank.items():
            if key not in seen and val is not None and str(val).strip() != "":
                lines.append(f"   {key}: {val}")

    if res.custom_rank:
        lines.append("   [自定义/机构目录]")
        for item in res.custom_rank[:10]:
            if isinstance(item, dict):
                name = item.get("abbName") or item.get("fullName") or item.get("uuid") or "自定义"
                rank = item.get("rank") or item.get("oneRankText") or ""
                if rank:
                    lines.append(f"      {name}: {rank}")

    return "\n".join(lines)
