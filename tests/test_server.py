"""End-to-end tests for MCP tool functions."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from cas_journal_mcp import server
from cas_journal_mcp.easyscholar import EasyScholarClient, EasyScholarResult
from cas_journal_mcp.store import JournalStore

REPO_DATA_DIR = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture()
def configured_server(tmp_path: Path):
    store = JournalStore(data_dir=REPO_DATA_DIR, cache_dir=tmp_path)
    es = EasyScholarClient(secret_key="", cache_dir=tmp_path)
    server.set_dependencies(store=store, easyscholar=es)
    yield store, es
    store.close()
    es.close()


def test_mcp_search_compare_warning_and_status(configured_server) -> None:
    out = server.search_journal("Nature", top_n=1)
    assert "NATURE" in out.upper()
    assert "中科院大类" in out

    cmp_out = server.compare_journals("Nature, Science")
    assert "NATURE" in cmp_out.upper()
    assert "SCIENCE" in cmp_out.upper()

    warn_out = server.check_warning("Wireless Personal Communications")
    assert "预警原因: 论文工厂" in warn_out

    ok_out = server.check_warning("Nature")
    assert "[OK]" in ok_out

    status_out = server.server_status()
    assert "WoS/CAS 期刊数" in status_out
    assert "EasyScholar 实时接口" in status_out


def test_query_easyscholar_falls_back_to_local_when_unconfigured(configured_server) -> None:
    out = server.query_easyscholar("Nature")
    assert "EASYSCHOLAR_SECRET_KEY" in out
    assert "本地离线库兜底结果" in out
    assert "NATURE" in out.upper()


def test_search_journal_with_live_flag_enriches_result(configured_server) -> None:
    _, es = configured_server
    fake_res = EasyScholarResult(
        ok=True,
        status="ok",
        journal="Nature",
        official_rank={"sciif": "50.5", "sci": "Q1"},
        custom_rank=[],
        from_cache=False,
    )
    with patch.object(es, "query", return_value=fake_res):
        out = server.search_journal("Nature", top_n=1, live=True)
        assert "NATURE" in out.upper()
        assert "[EasyScholar · 实时查询]" in out
        assert "JCR IF: 50.5" in out
