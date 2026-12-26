"""Tests for the SQLite-backed local JournalStore."""

from __future__ import annotations

from pathlib import Path

from cas_journal_mcp.store import JournalStore

REPO_DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def test_store_loads_bundled_datasets(tmp_path: Path) -> None:
    store = JournalStore(data_dir=REPO_DATA_DIR, cache_dir=tmp_path)
    try:
        stats = store.stats()
        assert stats["wos_journals"] > 10000
        assert stats["wos_issns"] > 10000
        assert stats["warning_journals"] > 0
        assert stats["cn_journals"] > 5000
        assert (tmp_path / "journals.db").is_file()
    finally:
        store.close()


def test_store_reuses_sqlite_cache_on_second_open(tmp_path: Path) -> None:
    store1 = JournalStore(data_dir=REPO_DATA_DIR, cache_dir=tmp_path)
    count1 = store1.stats()["wos_journals"]
    store1.close()

    store2 = JournalStore(data_dir=REPO_DATA_DIR, cache_dir=tmp_path)
    try:
        assert store2.stats()["wos_journals"] == count1
    finally:
        store2.close()


def test_search_wos_and_issn_lookup(tmp_path: Path) -> None:
    store = JournalStore(data_dir=REPO_DATA_DIR, cache_dir=tmp_path)
    try:
        res = store.search_wos("Nature", top_n=5)
        assert len(res) == 1
        assert res[0]["journal"].lower() == "nature"
        assert res[0]["is_top"] == 1

        # Both hyphenated and unhyphenated ISSN should work
        by_issn = store.get_wos_by_issn("0028-0836")
        assert by_issn is not None
        assert by_issn["journal"].lower() == "nature"

        by_issn_plain = store.get_wos_by_issn("00280836")
        assert by_issn_plain is not None
        assert by_issn_plain["journal"].lower() == "nature"
    finally:
        store.close()


def test_warning_reason_is_preserved(tmp_path: Path) -> None:
    store = JournalStore(data_dir=REPO_DATA_DIR, cache_dir=tmp_path)
    try:
        res = store.search_wos("Wireless Personal Communications", top_n=1)
        assert len(res) == 1
        row = res[0]
        assert row["is_warning"] == 1
        assert row["warning_reason"] == "论文工厂"
    finally:
        store.close()


def test_top_journals_matches_english_subcategory(tmp_path: Path) -> None:
    store = JournalStore(data_dir=REPO_DATA_DIR, cache_dir=tmp_path)
    try:
        top_rs = store.get_top_wos(field="remote sensing", top_n=5)
        assert len(top_rs) > 0
        # Results should be sorted by IF descending
        ifs = [r["if_2024_num"] for r in top_rs if r["if_2024_num"] is not None]
        assert ifs == sorted(ifs, reverse=True)
    finally:
        store.close()


def test_cnki_search_issn_and_core_filter(tmp_path: Path) -> None:
    store = JournalStore(data_dir=REPO_DATA_DIR, cache_dir=tmp_path)
    try:
        res = store.search_cn("地理学报", top_n=3)
        assert len(res) >= 1
        assert res[0]["journal"] == "地理学报"
        assert res[0]["cscd_core"] == 1

        by_issn = store.get_cn_by_issn("0375-5444")
        assert by_issn is not None
        assert by_issn["journal"] == "地理学报"

        geo_cscd = store.get_cn_core(field="地理", system="cscd", top_n=5)
        assert len(geo_cscd) > 0
        assert all(r["cscd_core"] == 1 for r in geo_cscd)
    finally:
        store.close()
