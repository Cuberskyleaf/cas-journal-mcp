"""Tests for the EasyScholar Open API client and SQLite TTL cache."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path
from unittest.mock import patch

from cas_journal_mcp.easyscholar import EasyScholarClient, format_easyscholar_result


class _FakeResponse:
    def __init__(self, payload: dict) -> None:
        self._data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self) -> bytes:
        return self._data

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_unconfigured_client_returns_clear_message(tmp_path: Path) -> None:
    client = EasyScholarClient(secret_key="", cache_dir=tmp_path)
    try:
        assert not client.is_configured
        res = client.query("Nature")
        assert not res.ok
        assert res.status == "unconfigured"
        assert "EASYSCHOLAR_SECRET_KEY" in res.message
    finally:
        client.close()


def test_live_query_caches_result_and_avoids_duplicate_http(tmp_path: Path) -> None:
    sample_payload = {
        "code": 200,
        "msg": "SUCCESS",
        "data": {
            "officialRank": {
                "all": {
                    "sciif": "11.1",
                    "sci": "Q1",
                    "sciUp": "地球科学 1区",
                    "sciUpTop": "Top",
                }
            },
            "customRank": {"rankInfo": []},
        },
    }

    client = EasyScholarClient(secret_key="demo-key", cache_dir=tmp_path, ttl_days=30)
    try:
        with patch("urllib.request.urlopen", return_value=_FakeResponse(sample_payload)) as mock_open:
            first = client.query("Remote Sensing of Environment")
            assert first.ok
            assert not first.from_cache
            assert first.status == "ok"
            assert first.official_rank["sciif"] == "11.1"
            assert mock_open.call_count == 1

            # Second call should hit SQLite cache
            second = client.query("remote sensing of environment")
            assert second.ok
            assert second.from_cache
            assert second.status == "cached"
            assert mock_open.call_count == 1

            # force_refresh should bypass cache
            third = client.query("Remote Sensing of Environment", force_refresh=True)
            assert third.ok
            assert not third.from_cache
            assert mock_open.call_count == 2

            formatted = format_easyscholar_result(first)
            assert "JCR IF: 11.1" in formatted
            assert "地球科学 1区" in formatted
    finally:
        client.close()


def test_http_402_and_429_degrade_gracefully(tmp_path: Path) -> None:
    client = EasyScholarClient(secret_key="demo-key", cache_dir=tmp_path)
    try:
        err_402 = urllib.error.HTTPError(
            url="https://www.easyscholar.cc/open/getPublicationRank",
            code=402,
            msg="Payment Required",
            hdrs=None,
            fp=io.BytesIO(b""),
        )
        with patch("urllib.request.urlopen", side_effect=err_402):
            res_402 = client.query("Nature")
            assert not res_402.ok
            assert res_402.status == "quota_exceeded"
            assert "402" in res_402.message

        err_429 = urllib.error.HTTPError(
            url="https://www.easyscholar.cc/open/getPublicationRank",
            code=429,
            msg="Too Many Requests",
            hdrs=None,
            fp=io.BytesIO(b""),
        )
        with patch("urllib.request.urlopen", side_effect=err_429):
            res_429 = client.query("Science")
            assert not res_429.ok
            assert res_429.status == "rate_limited"
            assert "429" in res_429.message
    finally:
        client.close()
