# CAS Journal MCP

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![MCP](https://img.shields.io/badge/MCP-Enabled-6e45d6)](https://modelcontextprotocol.io)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](https://python.org)

MCP (Model Context Protocol) server for querying **Chinese Academy of Sciences (CAS) journal rankings**, **JCR Impact Factors**, **Chinese domestic journal rankings (CSCD / PKU Core / CSSCI / AMI)**, and optional **EasyScholar real-time journal rankings** — powered by a lightweight local SQLite engine (zero `pandas` dependency).

---

## ✨ Features

- ⚡ **Fast SQLite Engine (Zero `pandas`)** — builds and caches a local SQLite database on first launch; subsequent startups take milliseconds
- 🌐 **Optional EasyScholar Live API** — configure `EASYSCHOLAR_SECRET_KEY` to query 30+ live ranking systems (latest JCR, 新锐分区, CCF, ABDC, university lists) with 30-day local SQLite caching and automatic offline fallback
- 🔍 **Journal Search & ISSN Lookup** — fuzzy name search and hyphen-insensitive ISSN lookup for both WoS/CAS and CNKI datasets
- 📊 **Compare & Top Lists** — side-by-side multi-journal comparison and CAS Top-tier / CNKI core journal leaderboards by discipline (supports English & Chinese discipline keywords)
- ⚠️ **Warning List with Reasons** — checks the 2025 International Journal Warning List and displays the specific warning reason
- 🧠 **AI-Ready** — standard `pyproject.toml` packaging with `cas-journal-mcp` CLI entrypoint for Claude Code, Cursor, Antigravity, and other MCP clients

## 📦 Data Sources

| Dataset | Description | Period |
|---------|-------------|--------|
| **FQBJCR2025** | CAS Journal Ranking (升级版, final official CAS edition) | 2025 |
| **JCR2024** | JCR Impact Factor | 2024 |
| **GJQKYJMD2025** | International Journal Warning List (with reasons) | 2025 |
| **CNKI Journals** | Chinese journal rankings (CSCD/PKU Core/CSSCI/AMI) + CNKI IF | 2023–2024 |
| **EasyScholar API** *(optional)* | Live multi-system rankings (JCR, 新锐分区, CCF, etc.) | Real-time |

> **Note on CAS Official Website**: The CAS National Science Library ceased updating the official CAS Journal Ranking after the 2025 edition, and `fenqubiao.com` / its official API retired in September 2026. The bundled `FQBJCR2025` dataset serves as the complete offline final baseline, while the optional **EasyScholar Open API** provides ongoing real-time updates.

Offline data courtesy of [ShowJCR](https://github.com/hitfyd/ShowJCR) and [cnki-journal-info](https://github.com/doublessay/cnki-journal-info).

## 🚀 Quick Start

### Prerequisites

- Python ≥ 3.10 (`pip` or `uv`)

### Install

```bash
git clone https://github.com/Cuberskyleaf/cas-journal-mcp.git
cd cas-journal-mcp

# Recommended: editable install (exposes `cas-journal-mcp` CLI)
pip install -e .

# Or install dependencies only
pip install -r requirements.txt
```

### Configure in Your MCP Client (Claude Code / Cursor / Antigravity)

**Offline mode (zero API key required):**

```json
{
  "mcpServers": {
    "cas-journal": {
      "command": "cas-journal-mcp"
    }
  }
}
```

Or run `server.py` directly without installing the CLI:

```json
{
  "mcpServers": {
    "cas-journal": {
      "command": "python",
      "args": ["path/to/cas-journal-mcp/server.py"]
    }
  }
}
```

**With optional EasyScholar real-time queries:**

1. Register / log in at [EasyScholar](https://www.easyscholar.cc/) and copy your Secret Key from **用户中心 → 开放接口**.
2. Pass `EASYSCHOLAR_SECRET_KEY` in the MCP `env` block:

```json
{
  "mcpServers": {
    "cas-journal": {
      "command": "cas-journal-mcp",
      "env": {
        "EASYSCHOLAR_SECRET_KEY": "your-secret-key-here",
        "EASYSCHOLAR_CACHE_TTL_DAYS": "30"
      }
    }
  }
}
```

> Results from EasyScholar are automatically cached in `~/.cache/cas-journal-mcp/easyscholar_cache.db` (default 30 days) to save daily free quota and avoid `429` rate limits. On quota exhaustion (`402`), rate limiting (`429`), or network failure, queries gracefully fall back to the local SQLite database.

## 🛠️ Available Tools

| Tool | Description | Example |
|------|-------------|---------|
| `search_journal` | Search WoS journals by name (optional `live=True` for EasyScholar) | `"Nature"`, `"Remote Sensing"` |
| `search_by_issn` | Lookup WoS journal by ISSN (`0028-0836` or `00280836`) | `"0028-0836"` |
| `compare_journals` | Compare multiple journals side-by-side (CAS/JCR) | `"Nature, Science, Cell"` |
| `check_warning` | Check 2025 warning list status and specific warning reason | `"Wireless Personal Communications"` |
| `get_top_journals` | List CAS Top journals by field (matches major & sub-categories) | `"remote sensing"`, `"计算机"` |
| `query_easyscholar` | Live EasyScholar query with 30-day SQLite cache & local fallback | `"Remote Sensing of Environment"` |
| `server_status` | Show local SQLite stats and EasyScholar cache/config status | — |
| `search_cn_journal` | Search Chinese journals (CSCD/PKU/CSSCI/AMI) | `"地理学报"`, `"经济研究"` |
| `search_cn_by_issn` | Lookup Chinese journal by ISSN | `"0375-5444"` |
| `get_cn_core_journals` | List Chinese core journals by field & system | `"地理", "cscd"`, `"经济", "cssci"` |

## 🧪 Development & Testing

```bash
pip install -e ".[dev]"
ruff check src tests server.py
pytest -v
```

## 📄 License

[MIT](LICENSE) © [Cyanwoo Rain](https://github.com/Cuberskyleaf)

---

<br>

## 中文说明

### 简介

CAS Journal MCP 是一个基于 MCP (Model Context Protocol) 的期刊查询服务：
- **本地 SQLite 极速离线引擎**：彻底移除 `pandas` 重依赖，首次启动自动构建本地 SQLite 索引，后续毫秒级启动；
- **内置完整离线数据**：中科院分区表 2025 终版（FQBJCR2025）、JCR 2024 影响因子、2025 国际期刊预警名单（含具体预警原因）及 CNKI 中文核心期刊（CSCD / 北大核心 / CSSCI / AMI）；
- **可选 EasyScholar 实时接口**：配置 `EASYSCHOLAR_SECRET_KEY` 后，可实时查询最新 JCR、新锐分区、CCF、高校自定义目录等 30+ 体系，自动本地缓存 30 天省额度，并在额度不足（402）、限流（429）或断网时自动回退到本地库。

### 快速配置

在 Claude Code / Cursor / Antigravity 的 MCP 配置中添加：

```json
{
  "mcpServers": {
    "cas-journal": {
      "command": "python",
      "args": ["path/to/cas-journal-mcp/server.py"],
      "env": {
        "EASYSCHOLAR_SECRET_KEY": "可选，不填则纯离线运行"
      }
    }
  }
}
```

### 免责声明

离线数据来源于公开的第三方数据集（[ShowJCR](https://github.com/hitfyd/ShowJCR)、[cnki-journal-info](https://github.com/doublessay/cnki-journal-info)），实时数据来源于 EasyScholar 开放接口。本工具仅供科研辅助参考，涉及职称评定或成果认定请以本单位科研管理部门文件为准。
