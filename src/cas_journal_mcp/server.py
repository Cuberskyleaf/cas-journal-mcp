"""CAS Journal MCP Server.

Provides fast offline journal queries backed by SQLite (CAS 2025 final ranking,
JCR 2024, 2025 Warning List, CNKI Chinese core rankings) plus optional real-time
queries via the EasyScholar Open API with local TTL caching.
"""

from __future__ import annotations

import os
import threading
from typing import Any

# Suppress FastMCP banner — must be set BEFORE importing fastmcp
os.environ.setdefault("FASTMCP_QUIET", "1")

from fastmcp import FastMCP

from cas_journal_mcp.easyscholar import EasyScholarClient, format_easyscholar_result
from cas_journal_mcp.store import JournalStore

mcp = FastMCP(
    "CAS Journal MCP",
    instructions=(
        "中科院期刊分区（2025终版/新锐分区）、JCR影响因子、中文核心期刊（CNKI）"
        "以及可选 EasyScholar 实时期刊评级查询服务"
    ),
)

_lock = threading.Lock()
_store: JournalStore | None = None
_easyscholar: EasyScholarClient | None = None


def get_store() -> JournalStore:
    """Return the process-wide lazy-initialized JournalStore."""
    global _store
    if _store is None:
        with _lock:
            if _store is None:
                _store = JournalStore()
    return _store


def get_easyscholar() -> EasyScholarClient:
    """Return the process-wide lazy-initialized EasyScholarClient."""
    global _easyscholar
    if _easyscholar is None:
        with _lock:
            if _easyscholar is None:
                _easyscholar = EasyScholarClient()
    return _easyscholar


def set_dependencies(
    store: JournalStore | None = None,
    easyscholar: EasyScholarClient | None = None,
) -> None:
    """Override store/client instances (primarily for testing)."""
    global _store, _easyscholar
    with _lock:
        if store is not None:
            _store = store
        if easyscholar is not None:
            _easyscholar = easyscholar


# ── Formatters ───────────────────────────────────────────────────────


def format_journal(row: dict[str, Any]) -> str:
    """Format a WoS/CAS/JCR journal row as readable text."""
    lines = [
        f"[ {row['journal']}",
        f"   ISSN: {row.get('issn_eissn') or 'N/A'}",
        f"   WoS: {row.get('wos') or 'N/A'}",
    ]

    cas_major = row.get("major_cat") or ""
    cas_rank = row.get("major_rank") or ""
    top_mark = " [Top]Top期刊" if row.get("is_top") else ""
    lines.append(f"   [CAS] 中科院大类: {cas_major} | {cas_rank}{top_mark}")

    for i in range(1, 7):
        subj = (row.get(f"sub{i}") or "").strip()
        subj_rank = (row.get(f"sub{i}_rank") or "").strip()
        if subj:
            lines.append(f"      小类{i}: {subj} | {subj_rank}")

    if_raw = (row.get("if_2024_raw") or "").strip()
    if if_raw:
        jcr_q = row.get("if_quartile_2024") or ""
        jcr_rank = row.get("if_rank_2024") or ""
        lines.append(f"   [IF] JCR IF(2024): {if_raw} | {jcr_q} | Rank: {jcr_rank}")
    else:
        lines.append("   [IF] JCR IF(2024): 无（可能为AHCI/ESCI期刊或未被JCR收录）")

    if row.get("is_warning"):
        reason = row.get("warning_reason") or "国际期刊预警名单(2025)"
        lines.append(f"   [!] 预警期刊！预警原因: {reason}")

    oa = row.get("open_access") or ""
    review = row.get("review") or ""
    lines.append(f"   [OA] OA: {oa} | 评审: {review}")

    return "\n".join(lines)


def format_cn_journal(row: dict[str, Any]) -> str:
    """Format a CNKI Chinese journal row with domestic ranking info."""
    lines = [
        f"[ {row['journal']}",
        f"   ISSN: {row.get('issn') or 'N/A'} | CN: {row.get('cn_code') or 'N/A'}",
    ]

    publisher = row.get("publisher") or ""
    if publisher:
        lines.append(f"   主办: {publisher}")

    lang = row.get("language") or "--"
    freq = row.get("frequency") or "--"
    founded = row.get("founded") or "--"
    lines.append(f"   语种: {lang} | 周期: {freq} | 创刊: {founded}")

    ranking_parts: list[str] = []
    flag_labels = (
        ("cscd_core", "CSCD核心"),
        ("cscd_extended", "CSCD扩展"),
        ("pku_core", "北大核心"),
        ("cssci", "CSSCI来源"),
        ("cssci_extended", "CSSCI扩展"),
        ("ami_authority", "AMI权威"),
        ("ami_core", "AMI核心"),
        ("ami_extended", "AMI扩展"),
        ("ami_archive", "AMI入库"),
        ("sci_indexed", "SCI"),
        ("ei_indexed", "EI"),
        ("cstpcd", "中国科技核心"),
    )
    for col, label in flag_labels:
        if row.get(col):
            ranking_parts.append(label)

    if ranking_parts:
        lines.append(f"   [国内分级] {', '.join(ranking_parts)}")
    else:
        lines.append("   [国内分级] 无核心标识")

    if_comp = row.get("if_composite")
    if_comp2 = row.get("if_comprehensive")
    if if_comp is not None and if_comp > 0:
        comp2_str = f"{if_comp2:.3f}" if if_comp2 is not None else "N/A"
        lines.append(f"   [CNKI-IF] 复合IF: {if_comp:.3f} | 综合IF: {comp2_str}")
    else:
        lines.append("   [CNKI-IF] 暂无影响因子")

    disc = row.get("discipline") or ""
    subdisc = row.get("sub_discipline") or ""
    if disc:
        lines.append(f"   [学科] {disc} | {subdisc}")

    return "\n".join(lines)


# ── MCP Tools: WoS / CAS / JCR ───────────────────────────────────────


@mcp.tool()
def search_journal(name: str, top_n: int = 5, live: bool = False) -> str:
    """通过期刊名称搜索中科院分区和JCR影响因子。

    支持中英文期刊名与部分匹配。返回中科院大类/小类分区、Top标识、
    JCR影响因子(2024)、JCR分区、预警状态及真实预警原因。
    当 live=True 且已配置 EASYSCHOLAR_SECRET_KEY 时，会附加 EasyScholar 实时全维度评级。

    Args:
        name: 期刊名称（支持部分匹配，不区分大小写）
        top_n: 返回的最大结果数（默认5）
        live: 是否同时查询 EasyScholar 实时最新评级（需配置 EASYSCHOLAR_SECRET_KEY，默认False）
    """
    store = get_store()
    results = store.search_wos(name, top_n)

    lines: list[str] = []
    if results:
        lines.append(f"找到 {len(results)} 条本地结果（查询: '{name}'）：\n")
        for row in results:
            lines.append(format_journal(row))
            lines.append("")
    else:
        lines.append(f"本地数据库未找到与 '{name}' 匹配的 WoS 期刊。")

    if live:
        target_name = results[0]["journal"] if results else name
        es_res = get_easyscholar().query(target_name)
        lines.append(format_easyscholar_result(es_res))

    return "\n".join(lines).strip()


@mcp.tool()
def search_by_issn(issn: str) -> str:
    """通过ISSN号查询WoS期刊的中科院分区与JCR信息。

    Args:
        issn: 期刊ISSN号（如 0028-0836 或 00280836）
    """
    row = get_store().get_wos_by_issn(issn)
    if row is None:
        return f"未找到 ISSN '{issn}' 对应的期刊。"
    return format_journal(row)


@mcp.tool()
def compare_journals(names: str) -> str:
    """对比多个期刊的中科院分区和影响因子。

    Args:
        names: 期刊名称列表，用英文逗号分隔（如 "Nature,Science,Cell"）
    """
    journals = [n.strip() for n in names.split(",") if n.strip()]
    if not journals:
        return "请提供至少一个期刊名称。"

    store = get_store()
    lines = [
        f"[IF] 期刊对比（{len(journals)}本）：\n",
        f"{'期刊':<30} {'中科院大类':<15} {'大类分区':<8} {'Top':<4} {'IF(2024)':<10} {'JCR分区':<8} {'预警':<4}",
        "-" * 85,
    ]

    for name in journals:
        results = store.search_wos(name, 1)
        if not results:
            lines.append(f"{name[:30]:<30} {'-- 未找到 --':>55}")
            continue
        row = results[0]
        journal_name = str(row["journal"])[:28]
        cas_major = str(row.get("major_cat") or "")[:13]
        cas_rank = str(row.get("major_rank") or "")
        is_top = "是" if row.get("is_top") else ""
        if_num = row.get("if_2024_num")
        if if_num is not None:
            if_val = f"{if_num:.1f}"
        else:
            if_val = (row.get("if_2024_raw") or "").strip() or "N/A"
        jcr_q = str(row.get("if_quartile_2024") or "")
        warning = "[!]" if row.get("is_warning") else ""
        lines.append(
            f"{journal_name:<30} {cas_major:<15} {cas_rank:<8} {is_top:<4} {if_val:<10} {jcr_q:<8} {warning:<4}"
        )

    return "\n".join(lines)


@mcp.tool()
def check_warning(name: str) -> str:
    """检查期刊是否在2025年国际期刊预警名单中，并展示具体预警原因。

    Args:
        name: 期刊名称
    """
    results = get_store().search_wos(name, 1)
    if not results:
        return f"未找到期刊 '{name}'。"

    row = results[0]
    if row.get("is_warning"):
        reason = row.get("warning_reason") or "国际期刊预警名单(2025)"
        return (
            f"[!] **{row['journal']}** 在2025年国际期刊预警名单中！\n"
            f"   预警原因: {reason}"
        )
    return f"[OK] **{row['journal']}** 不在2025年国际期刊预警名单中。"


@mcp.tool()
def get_top_journals(field: str = "", top_n: int = 10) -> str:
    """按学科领域列出中科院Top期刊（大类1区或Top标识），支持匹配大类与中英文小类名称。

    Args:
        field: 学科领域关键词（中英文均可，如"地理"/"geography"/"remote sensing"/"计算机"）
        top_n: 返回数量（默认10）
    """
    candidates = get_store().get_top_wos(field=field, top_n=top_n)
    if not candidates:
        return f"未找到学科 '{field}' 相关的Top期刊。请尝试其他关键词。"

    header_scope = f"学科: {field}" if field else "全部领域"
    lines = [f"[Top] 中科院Top期刊（{header_scope}，IF排序前{top_n}）：\n"]
    for row in candidates:
        if_num = row.get("if_2024_num")
        if if_num is not None:
            if_val = f"IF={if_num:.1f}"
        elif row.get("if_2024_raw"):
            if_val = f"IF={row['if_2024_raw']}"
        else:
            if_val = ""
        is_top = "[Top]" if row.get("is_top") else f"{row.get('major_rank', '')}"
        lines.append(
            f"  {row['journal'][:50]:<52} {(row.get('major_cat') or '')[:20]:<20} {is_top:<6} {if_val}"
        )

    return "\n".join(lines)


# ── MCP Tools: EasyScholar Live API ──────────────────────────────────


@mcp.tool()
def query_easyscholar(name: str, force_refresh: bool = False) -> str:
    """通过 EasyScholar 开放接口实时查询最新期刊分级（覆盖最新JCR、新锐分区、CCF、高校目录等30+体系）。

    结果默认缓存在本地 SQLite 中（30天有效），避免重复消耗每日免费额度。
    如未配置 EASYSCHOLAR_SECRET_KEY 或遇到额度/限流错误，将自动附带本地离线库结果作为兜底。

    Args:
        name: 完整期刊名称（建议使用官方全称，如 "Remote Sensing of Environment" 或 "地理学报"）
        force_refresh: 是否跳过本地缓存强制联网刷新（默认False）
    """
    es_res = get_easyscholar().query(name, force_refresh=force_refresh)
    if es_res.ok:
        return format_easyscholar_result(es_res)

    # Graceful fallback to local offline store
    lines = [format_easyscholar_result(es_res)]
    store = get_store()
    local_wos = store.search_wos(name, 1)
    if local_wos:
        lines.append("\n── 本地离线库兜底结果 (CAS 2025 / JCR 2024) ──")
        lines.append(format_journal(local_wos[0]))
    else:
        local_cn = store.search_cn(name, 1)
        if local_cn:
            lines.append("\n── 本地离线库兜底结果 (CNKI) ──")
            lines.append(format_cn_journal(local_cn[0]))
    return "\n".join(lines)


@mcp.tool()
def server_status() -> str:
    """查看本地SQLite数据库统计信息与 EasyScholar 实时接口配置状态。"""
    s = get_store().stats()
    es = get_easyscholar().cache_stats()
    es_state = "已配置 (可用)" if es["configured"] else "未配置 (仅使用本地离线库)"
    return "\n".join(
        [
            "[CAS Journal MCP Status]",
            f"  WoS/CAS 期刊数: {s['wos_journals']} (ISSN 索引: {s['wos_issns']}, 预警: {s['warning_journals']})",
            f"  CNKI 中文期刊数: {s['cn_journals']} (ISSN 索引: {s['cn_issns']})",
            f"  本地 SQLite 数据库: {s['db_path']}",
            f"  EasyScholar 实时接口: {es_state}",
            f"  EasyScholar 缓存条目: {es['cached_entries']} (TTL: {es['ttl_days']} 天, 路径: {es['cache_path']})",
        ]
    )


# ── MCP Tools: Chinese Journals (CNKI) ───────────────────────────────


@mcp.tool()
def search_cn_journal(name: str, top_n: int = 5) -> str:
    """搜索中文期刊的国内分级信息（CSCD、北大核心、CSSCI、AMI等）和CNKI影响因子。

    Args:
        name: 期刊名称（支持部分匹配，中英文均可，不区分大小写）
        top_n: 返回的最大结果数（默认5）
    """
    store = get_store()
    if store.stats()["cn_journals"] == 0:
        return "中文期刊数据未加载。请确保 data/CNKI-journals-UTF8.csv 存在。"

    results = store.search_cn(name, top_n)
    if not results:
        return f"未找到与 '{name}' 匹配的中文期刊。请尝试更完整的名称。"

    lines = [f"找到 {len(results)} 条中文期刊结果（查询: '{name}'）：\n"]
    for row in results:
        lines.append(format_cn_journal(row))
        lines.append("")
    return "\n".join(lines)


@mcp.tool()
def search_cn_by_issn(issn: str) -> str:
    """通过ISSN号查询中文期刊的国内分级信息。

    Args:
        issn: 期刊ISSN号（如 0375-5444）
    """
    store = get_store()
    if store.stats()["cn_journals"] == 0:
        return "中文期刊数据未加载。"
    row = store.get_cn_by_issn(issn)
    if row is None:
        return f"未找到 ISSN '{issn}' 对应的中文期刊。"
    return format_cn_journal(row)


@mcp.tool()
def get_cn_core_journals(field: str = "", system: str = "all", top_n: int = 20) -> str:
    """按学科领域和分级系统列出中文核心期刊。

    Args:
        field: 学科关键词（如"地理"/"计算机"/"经济"），留空为全部学科
        system: 分级系统 — "cscd" / "pku" / "cssci" / "ami" / "all"（默认）
        top_n: 返回数量（默认20），按CNKI复合IF降序排列
    """
    store = get_store()
    if store.stats()["cn_journals"] == 0:
        return "中文期刊数据未加载。"

    sys_names = {
        "cscd": "CSCD核心",
        "pku": "北大核心",
        "cssci": "CSSCI",
        "ami": "AMI核心/权威",
        "all": "核心期刊",
    }
    sys_key = system.lower().strip()
    sys_name = sys_names.get(sys_key, "核心期刊")

    candidates = store.get_cn_core(field=field, system=sys_key, top_n=top_n)
    if not candidates:
        return f"未找到学科 '{field}' 中属于 {sys_name} 的中文期刊。"

    header_scope = f"学科: {field}" if field else "全部学科"
    lines = [
        f"[中文核心] {sys_name}（{header_scope}，按CNKI复合IF降序，前{top_n}）：\n"
    ]
    for row in candidates:
        badges: list[str] = []
        if row.get("cscd_core"):
            badges.append("CSCD")
        if row.get("pku_core"):
            badges.append("北大核心")
        if row.get("cssci"):
            badges.append("CSSCI")
        if row.get("ami_authority"):
            badges.append("AMI权威")
        elif row.get("ami_core"):
            badges.append("AMI核心")

        if_comp = row.get("if_composite")
        if_val = f"IF={if_comp:.3f}" if if_comp is not None and if_comp > 0 else ""
        journal_name = str(row["journal"])[:40]
        badges_str = ", ".join(badges)[:36]
        lines.append(f"  {journal_name:<42} {badges_str:<38} {if_val}")

    return "\n".join(lines)


def main() -> None:
    """CLI entrypoint for `cas-journal-mcp`."""
    mcp.run()


if __name__ == "__main__":
    main()
