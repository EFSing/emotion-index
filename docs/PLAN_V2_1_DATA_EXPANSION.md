# Emotion Index V2.1 数据扩容与研究分析增强开发计划（定稿版）

> [!NOTE]
> **文档定位**：本文件为已拍板定稿的 V2.1 工程实施方案（跨设备交接唯一开发蓝图）。所有新增与改动严格遵守 [AGENTS.md](../AGENTS.md)、[ARCHITECTURE.md](ARCHITECTURE.md)、[SPEC_V2.md](SPEC_V2.md) 与 [test_architecture.py](../tests/test_architecture.py) 的全部红线：
> - 7 层单向无环架构（`domain` → `{sources, sentiment, research, reporting, integrations}` → `app`），`app` 层禁止直接导入 `os` 或做文件 I/O，纯计算层禁止 I/O、网络与系统时钟；
> - 纯 Python 3.12+ 标准库，**零新增第三方依赖**，**严禁 `akshare`**；
> - **严禁**任何验证码绕过、签名逆向硬破解或反爬对抗代码；
> - 严守 Point-in-Time 防未来泄漏契约（`published_at <= available_at <= cutoff_at`），历史回溯数据物理隔离并强制标记 `POST_HOC_UNVERIFIED`；
> - 保留 DeepSeek 谷值 5 折门禁、内容哈希 SQLite 缓存与每日配额事务。

---

## 一、 背景诊断与已拍板决策

在 `2026-11-29` 实盘验收中发现，现有 V2 流水线存在 5 个结构性数据量瓶颈（导致 US 仅有效 173 条 / 打分 100 条、`DEFENSIVE_DIVIDEND` 0 条；CN 仅有效 147 条 / 打分 100 条、`DEFENSIVE_DIVIDEND` 仅 1 条、财联社仅 20 条、ApeWisdom 抓了却被丢弃、`volume_baseline_days = 0`）：
1. **单日单次冻结 + 同日 `REUSED` 锁死**：盘中仅收盘抓一次，高流速流（财联社/StockTwits）损失 80%–90% 盘中数据，且 `PARTIAL` 当日无法补采、`load_market_posts` 仅读单 UTC 日不跨零点合并。
2. **免费公开源无翻页、覆盖面窄、过滤偏严**：StockTwits 仅 6 标的各 1 页；Bluesky 无 `cursor` 翻页且关键词/代码过滤偏窄；ApeWisdom 占 20% 权重却直接跳过（`AGGREGATE_ONLY`）；`rss_feeds.py` 硬编码少量单 URL 环境变量；Finnhub 仅调付费受限的 `news-sentiment` 而未接免费新闻流。
3. **板块预路由仅认精确 ETF 代码**：中文快讯与海外讨论极少直接写 `510880.SH` 等代码，导致绝大多数帖子预路由落入 `BROAD_MARKET`。
4. **Top-100 截断无板块保底**：仅按平台权重分层不按板块保底，弱势板块（防御红利、高弹性题材）被饿死，且未对同文转载去重。
5. **全量数据无分析出口 & 历史冷启动缺深度**：超额未送审帖子未沉淀为研究宽表，且严格点时上线缺少隔离的历史探索样本。

### 已锁定拍板结论

| 决策项 | 已锁定结论 |
| :--- | :--- |
| **分支与治理收口（Phase 0）** | 直接基于 `codex/deepseek-flash-deploy` 分支完成文档收口并合入 `main`，再按 `PR-5 → PR-6 → PR-7 → PR-8` 在单一工作树内分阶段建分支开发。 |
| **采集形态升级** | 盘中多批次不可变冻结采集（`capture --append`，独立 `available_at`、跨 UTC 日窗口合并、去重保留最早可见时刻）；向后兼容既有单文件日快照。 |
| **US 文本基础权重** | `stocktwits: 0.25`、`us_news: 0.25`、`bluesky: 0.20`、`chinese_news: 0.15`、`xueqiu: 0.15`；`xhs_weight: 0.30`。`apewisdom` 移出文本极性权重，升级为独立解析的 Reddit 热度信号（`apewisdom_heat`）。 |
| **CN 文本基础权重** | `cls: 0.30`、`chinese_news: 0.35`、`xueqiu: 0.25`、`jisilu: 0.10`；`xhs_weight: 0.40`。 |
| **DeepSeek 每日配额与抽样** | 默认 `DEFAULT_DAILY_LIMIT = 300`，支持环境变量 `EMOTION_INDEX_DAILY_LIMIT` 与命令行 `--daily-limit` 覆盖；升级为**同文指纹去重 + 板块保底 + 平台权重**双分层抽样；超额帖子保留在声量与研究数据仓中，不混入低质量词典分。 |
| **研究导出与历史回溯** | 新增 `emotion-index export`（只读研究 SQLite/JSONL 宽表，`POINT_IN_TIME_VERIFIED`）与 `emotion-index backfill`（物理隔离在 `.runtime/data/research_backfill/`，强制每条 `POST_HOC_UNVERIFIED`，永不触碰 `raw/` 或实盘 `ledger/`）。 |

---

## 二、 整体数据流与存储隔离蓝图

```mermaid
flowchart TD
    subgraph LiveCapture["实盘点时采集（POINT_IN_TIME_VERIFIED）"]
        TM["VPS 盘中多时段 Timer<br/>CN: 09:30/11:35/13:30/15:05(social) + 16:00(all)<br/>US: 09:30/12:30/15:30(social) + 17:30(all)"]
        TM --> CAP["capture --append --scope ...<br/>声明式 feeds.json + 有界分页器 PaginatedFeed"]
        CAP --> RAW[".runtime/data/raw/M/P/UTC-DATE/HHMMSSZ_hex8.json<br/>不可变原始字节 + SHA-256 + fetched_at==available_at"]
    end

    subgraph LiveCompute["实盘点时打分与日报（谷值 5 折窗口）"]
        RAW --> LOAD["load_market_posts / load_market_anchors<br/>跨 UTC 日扫描 · 帖子按最早 available_at 去重 · 盘面锚取最新收盘"]
        LOAD --> ROUTE["sources/filter.py::route_market_post<br/>精确代码优先 + 单板块中英文关键词预路由"]
        ROUTE --> SEL["app/scoring.py::_select_top_posts<br/>同文指纹去重 + 4板块保底 + 平台权重填满 Top-300+"]
        SEL --> DS["DeepSeek 谷值门禁 + SQLite 缓存 + 词典透明降级"]
        DS --> REP["HTML 日报 + emotion_summary.json(v2) + 实盘 JSONL 账本"]
    end

    subgraph ResearchExport["只读研究数据仓（全量实盘数据）"]
        RAW --> EXP["emotion-index export"]
        DS --> EXP
        REP --> EXP
        EXP --> RDB[".runtime/artifacts/research/M/emotion_research_M.sqlite<br/>posts / scores / daily_summary / market_anchors / apewisdom_heat"]
    end

    subgraph IsolatedBackfill["历史研究回溯（物理隔离 · 强制 POST_HOC_UNVERIFIED）"]
        BF["emotion-index backfill<br/>Yahoo/Cboe/腾讯历史日线 + GDELT 2.0 + Finnhub 历史新闻 + HN Algolia"]
        BF --> BRAW[".runtime/data/research_backfill/M/<br/>严禁写入 raw/ 与 live ledger"]
        BRAW --> BDB[".runtime/artifacts/research/M/backfill_start_end.sqlite<br/>每行 provenance=POST_HOC_UNVERIFIED"]
    end
```

---

## 三、 分阶段实施路线图（Phase 0 + PR-5 ～ PR-8）

> **执行铁律**：每个阶段严格在单一工作树内按 `git switch -c <branch>` 独立开发 → 全离线单测与架构静态门禁全绿 → `git diff --check` 与 `git status` 洁净核验 → 合并回 `main` 后再开启下一阶段。

### Phase 0：当前基线合入 `main`（跨设备开工第一步）

- 当前分支 `codex/deepseek-flash-deploy` 已包含 3 笔实盘兼容性提交（`611b48e`、`4216d7c`、`bcf7920`）以及本定稿计划与治理文档对齐提交。
- 在新设备恢复并确认远端 CI 全绿后，先将 `codex/deepseek-flash-deploy` 合并回 `main`（快进或 PR 合并），再从最新 `main` 切出 `PR-5`。

---

### PR-5：盘中多批次不可变冻结采集底座与跨 UTC 日回放

**分支名建议**：`feat/pr-5-intraday-multibatch-capture`

#### 1. 原始快照存储布局与向后兼容契约

| 格式 | 路径模板 | 适用场景 | 语义 |
| :--- | :--- | :--- | :--- |
| **V1 单日快照（兼容保留）** | `.runtime/data/raw/<M>/<P>/<YYYY-MM-DD>.json` | 默认 `capture`（不传 `--append`）与既有历史文件 | 当日若已存在则 `REUSED`，全失败不落盘允许重试 |
| **V2 多批次不可变快照（新增）** | `.runtime/data/raw/<M>/<P>/<YYYY-MM-DD>/<HHMMSSZ>_<hex8>.json` | `capture --append`（盘中/收盘多批次轮询） | 每轮成功响应写入独立不可变文件，绝不覆写旧批次；`PARTIAL` 后下次运行自动补采 |

V2 批次文件信封（`schema_version: 2`）：
```json
{
  "schema_version": 2,
  "market": "US",
  "platform": "stocktwits",
  "capture_date": "2026-11-30",
  "batch_id": "143005Z_a1b2c3d4",
  "fetched_at": "2026-11-30T14:30:05.123456+00:00",
  "available_at": "2026-11-30T14:30:05.123456+00:00",
  "responses": [
    {
      "source": "SPY",
      "reason": null,
      "http_status": 200,
      "fetched_at": "2026-11-30T14:30:01.000000+00:00",
      "available_at": "2026-11-30T14:30:01.000000+00:00",
      "sha256": "...",
      "payload_base64": "..."
    }
  ]
}
```

#### 2. 模块改动清单
- **`[MODIFY]` [src/emotion_index/integrations/capture.py](../src/emotion_index/integrations/capture.py)**
  - `capture_market(market, runtime=Path(".runtime"), *, env=None, clock=utc_now, append=False, scope="all") -> Path`
    - `scope` 校验为 `{"all", "social", "anchors"}`：`social` 跳过 `us_anchor`/`cn_anchor`；`anchors` 仅采盘面锚；`all` 全量采集。
    - `append=False` 保持既有行为；`append=True` 时每个成功响应数 `>= 1` 的平台原子写入 `<platform>/<YYYY-MM-DD>/<HHMMSSZ>_<hex8>.json`。
    - `xhs` 在 `append=True` 时比对当天已冻结 `sha256` 集合，相同内容不重复落盘并记 `ALREADY_FROZEN_TODAY`。
  - 新增 `iter_platform_snapshot_paths(raw_market: Path, platform: str, day: date) -> tuple[Path, ...]`。
  - `load_frozen_responses` 兼容 `schema_version in {1, 2}`。
- **`[MODIFY]` [src/emotion_index/integrations/frozen_posts.py](../src/emotion_index/integrations/frozen_posts.py)**
  - `capture_dates(raw_market)` 同时识别 `<platform>/<YYYY-MM-DD>.json` 与 `<platform>/<YYYY-MM-DD>/` 非空目录。
  - 新增 `utc_date_span(start_day: date, end_day: date) -> tuple[date, ...]`。
  - `load_market_posts(..., days: tuple[date, ...] | None = None)` 支持跨 UTC 日加载与多批次合并，逐批验签，单批损坏仅累加 `batches_invalid` / `invalid_responses`，诊断新增 `batches_loaded`。
- **`[MODIFY]` [src/emotion_index/integrations/frozen_anchors.py](../src/emotion_index/integrations/frozen_anchors.py)**
  - 使用 `iter_platform_snapshot_paths` 读取当日全部锚点批次，按 `fetched_at` 升序合并，确保收盘观测覆盖早盘观测且严格遵守 `fetched_at <= cutoff_at`。
- **`[MODIFY]` [src/emotion_index/app/scoring.py](../src/emotion_index/app/scoring.py)** & **[src/emotion_index/app/cli.py](../src/emotion_index/app/cli.py)**
  - `capture` 子命令新增 `--append` 与 `--scope {all,social,anchors}`。
  - `scoring.py` 按 `[window_start.date(), cutoff_at.date()]` 计算 `load_days` 并加载跨 UTC 零点帖子；`_deduplicate` 按 `available_at` 升序保留**最早可见快照**。
- **`[MODIFY]` [src/emotion_index/integrations/gdrive_sync.py](../src/emotion_index/integrations/gdrive_sync.py)**
  - `prune_raw_snapshots` 兼容清理旧单文件与新日期子目录 `<platform>/<YYYY-MM-DD>/<HHMMSSZ>_<hex8>.json`。
- **`[NEW]` / `[MODIFY]` `deploy/systemd/` 与 [deploy/systemd/README.md](../deploy/systemd/README.md)**
  - 新增 `emotion-index-cn-intraday.{service,timer}`（`Mon..Fri 09:30,11:35,13:30,15:05 Asia/Shanghai`，`--append --scope social`）；`16:00` 服务改为 `--append --scope all`。
  - 新增 `emotion-index-us-intraday.{service,timer}`（`Mon..Fri 09:30,12:30,15:30 America/New_York`，`--append --scope social`）；`17:30` 服务改为先 `--append --scope all` 再出报。

#### 阶段验收标准（PR-5）
- 离线单测覆盖：同日多批 `--append` 零篡改、`PARTIAL` 自动补采、跨 UTC 零点 24h 窗口合并、同帖跨批保留最早 `available_at`、晚于 `cutoff_at` 批次拦截、锚点取最新收盘、`prune_raw_snapshots` 双格式清理；`test_architecture.py` 全绿。

---

### PR-6：免费公开数据源广度与翻页扩容（零 AKShare / 零破解）

**分支名建议**：`feat/pr-6-free-sources-and-pagination`

#### 1. 声明式无凭证源配置（`[NEW]` `configs/feeds.json`）
- **US**：
  - `stocktwits`：20 只跨板块标的（`SPY, QQQ, DIA, XLK, SMH, NVDA, AAPL, MSFT, XLF, XLI, XLE, JPM, XLU, XLP, SCHD, TLT, XLV, IWM, ARKK, TSLA`），`max_pages=2`（`max=<min_id>` 翻页），`delay_seconds=0.3`。
  - `bluesky`：公开多作者财经 Feed 列表外置，`limit=100`，`max_pages=3`（`cursor` 翻页），`delay_seconds=0.2`。
  - `apewisdom`：`/api/v1.0/filter/all-stocks/page/{1..3}`（Top 300 Reddit 提及标的）。
  - `us_news_rss`（免 Key 免 RSSHub 标准 RSS，归入 `us_news`）：CNBC（Markets / Investing / Economy）、Yahoo Finance News、MarketWatch（Top Stories / MarketPulse）、Seeking Alpha Market Currents、Investing.com Stocks。
  - `finnhub_news`（复用已有 `EMOTION_INDEX_FINNHUB_TOKEN`，归入 `us_news`）：免费层 `/api/v1/news?category=general` + 7 只板块龙头 `/api/v1/company-news`（`NVDA, MSFT, JPM, XOM, PG, NEE, TSLA`，近 2 天）。
  - `rsshub_default_paths`：配置 `EMOTION_INDEX_RSSHUB_BASE_URL` 时自动拼接 `/wallstreetcn/live/global`、`/wallstreetcn/live/us-stock`、`/cls/telegraph`、`/jin10`。
- **CN**：
  - `cn_flash`（直连免登录公开 7x24 JSON，零 AKShare，归入 `chinese_news`）：华尔街见闻公开快讯（`a-stock-channel`、`global-channel`，`limit=50`）、新浪财经 7x24 直播（`zhibo_id=152`，`page=1..2`，`page_size=50`）、东方财富 7x24 快讯（`fastColumn=102, 103`，`pageSize=50`）。
  - `rsshub_default_paths`：配置 `EMOTION_INDEX_RSSHUB_BASE_URL` 时自动拼接财联社（`/cls/telegraph`、`/cls/depth/1000`、`/cls/hot`）、华尔街见闻（`/wallstreetcn/news/a-stock`、`/wallstreetcn/hot`）、金十（`/jin10`）、新浪滚动（`/sina/news/roll`）、格隆汇（`/gelonghui/live`）、集思录（`/jisilu`）。
  - 所有 `EMOTION_INDEX_RSS_<MARKET>_<SOURCE>_URL` 均向后兼容，并支持逗号/换行分隔多 URL。

#### 2. 权重配置更新（`[MODIFY]` [configs/weights.json](../configs/weights.json)）
```json
{
  "US": {
    "automatic": {
      "stocktwits": 0.25,
      "us_news": 0.25,
      "bluesky": 0.20,
      "chinese_news": 0.15,
      "xueqiu": 0.15
    },
    "xhs_weight": 0.30
  },
  "CN": {
    "automatic": {
      "cls": 0.30,
      "chinese_news": 0.35,
      "xueqiu": 0.25,
      "jisilu": 0.10
    },
    "xhs_weight": 0.40
  }
}
```

#### 3. 模块改动清单
- **`[MODIFY]` [src/emotion_index/domain/models.py](../src/emotion_index/domain/models.py)**：`SocialPost` 末尾新增向后兼容可选字段 `native_sentiment: str | None = None`（校验仅允许 `None | "BULLISH" | "BEARISH"`）。
- **`[MODIFY]` [src/emotion_index/integrations/providers/http.py](../src/emotion_index/integrations/providers/http.py)**：新增有界分页器 `PaginatedFeed`（支持 `max_pages`、`next_url` 回调、可注入 `sleeper` 节流，遇 429/错误/空页优雅停翻并保留已成功页）。
- **`[NEW]` `src/emotion_index/integrations/providers/feed_registry.py`**：加载校验 `configs/feeds.json`、展开 `EMOTION_INDEX_RSSHUB_BASE_URL` 与多 URL 环境变量。
- **`[MODIFY]` [stocktwits.py](../src/emotion_index/integrations/providers/stocktwits.py)、[bluesky.py](../src/emotion_index/integrations/providers/bluesky.py)、[apewisdom.py](../src/emotion_index/integrations/providers/apewisdom.py)、[rss_feeds.py](../src/emotion_index/integrations/providers/rss_feeds.py)**：接入 `feed_registry` 与 `PaginatedFeed`。
- **`[NEW]` `src/emotion_index/integrations/providers/finnhub_news.py`** & **`src/emotion_index/integrations/providers/cn_flash.py`**：接入 Finnhub 免费新闻与 CN 公开 7x24 快讯 JSON。
- **`[MODIFY]` [us_anchor.py](../src/emotion_index/integrations/providers/us_anchor.py)**：Finnhub 付费受限的 `news-sentiment` 仅在显式设 `EMOTION_INDEX_FINNHUB_SENTIMENT_ENABLED=1` 时请求。
- **`[MODIFY]` [frozen_posts.py](../src/emotion_index/integrations/frozen_posts.py)**：
  - 新增 `finnhub_news:*`、`wscn_live:*`、`sina_zhibo:*`、`eastmoney_flash:*` 解析；
  - StockTwits 提取原生 `entities.sentiment.basic` 写入 `SocialPost.native_sentiment`；
  - 扩展 Bluesky 美股关键词正则与主流大盘股代码集合；
  - 新增 `load_apewisdom_heat(raw_market, days, cutoff_at, sectors) -> dict` 输出至 `audit.apewisdom_heat`（严格兼容 `schema_version=2`）。

#### 阶段验收标准（PR-6）
- 离线桩测试覆盖全部新增解析器、分页器（第 2 页 429 保留第 1 页）、StockTwits 原生标签、ApeWisdom 3 页热度汇总、多 URL 与 RSSHub 基址展开、新权重校验；`test_architecture.py` 全绿。

---

### PR-7：板块关键词预路由 + DeepSeek 默认 300 配额与双分层打分升级

**分支名建议**：`feat/pr-7-sector-routing-and-stratified-quota`

#### 1. 板块关键词配置与纯计算预路由
- **`[NEW]` `configs/sector_keywords.json`**：为 US 与 CN 的 4 个非宽基风格板块（`TECH_GROWTH`、`CYCLICAL_FINANCE`、`DEFENSIVE_DIVIDEND`、`HIGH_BETA_THEME`）配置中英文关键词词表。
- **`[MODIFY]` [src/emotion_index/domain/market.py](../src/emotion_index/domain/market.py)**：`MarketSectors` 新增可选字段 `by_keyword: tuple[tuple[str, Sector], ...] = ()`，扩展 `from_mapping(market, groups, keywords=None)`。
- **`[MODIFY]` [src/emotion_index/sources/filter.py](../src/emotion_index/sources/filter.py)**：`route_market_post` 升级为纯内存两级路由（① `tickers` 精确匹配唯一非宽基板块优先；② 否则文本关键词匹配——ASCII 用词边界、中文用子串——仅命中唯一非宽基板块时归类，多命中或零命中归 `BROAD_MARKET`）。
- **`[MODIFY]` [src/emotion_index/integrations/frozen_posts.py](../src/emotion_index/integrations/frozen_posts.py)**：`load_market_config(market)` 自动加载 `configs/sector_keywords.json`。

#### 2. DeepSeek 默认 300 配额、同文指纹去重与双分层精选
- **`[MODIFY]` [src/emotion_index/integrations/deepseek_client.py](../src/emotion_index/integrations/deepseek_client.py)**：新增 `DEFAULT_DAILY_LIMIT = 300` 与 `configured_daily_limit(env=None) -> int`（读取 `EMOTION_INDEX_DAILY_LIMIT`，位于 `integrations` 层，严守 `app` 禁导入 `os` 门禁）。
- **`[MODIFY]` [src/emotion_index/app/cli.py](../src/emotion_index/app/cli.py)** & **[src/emotion_index/app/scoring.py](../src/emotion_index/app/scoring.py)**：
  - 配额优先级：CLI `--daily-limit` > `EMOTION_INDEX_DAILY_LIMIT` > `300`；
  - **选样前同文代表折叠**：同平台内 `content_hash(platform, normalize_text(text))` 相同的重复转载仅以最早/高互动 1 条代表占配额，打分后同组共享缓存结果不耗额外配额；
  - **双分层精选（`_select_top_posts`）**：
    - Stage 1（板块保底）：为 4 个风格板块各预留保底槽位（`daily_limit=300` 时每板块至少保底 20 条，小配额自动按比例兼容），板块内按平台权重 + 互动/时间排序抽取；
    - Stage 2（平台权重填满）：剩余配额沿用平台有效权重最大余额法填满，防无互动 RSS/快讯被饿死；
  - `audit.scoring` 新增 `sector_pre_routed_counts`、`deduplicated_same_text_count`、`native_sentiment_counts`。

#### 阶段验收标准（PR-7）
- 覆盖中英文关键词预路由与多板块冲突回落、`EMOTION_INDEX_DAILY_LIMIT` 优先级、默认 300 配额、弱势板块保底、同文转载共享缓存不耗配额；`test_architecture.py` 全绿。

---

### PR-8：只读研究数据仓导出 + 物理隔离的 `POST_HOC_UNVERIFIED` 历史回溯

**分支名建议**：`feat/pr-8-research-export-and-isolated-backfill`

#### 1. 只读研究宽表导出（`emotion-index export`）
- **`[NEW]` `src/emotion_index/integrations/research_export.py`** & **`src/emotion_index/app/research_export.py`**
- **CLI**：`emotion-index export --market {US,CN} [--start YYYY-MM-DD] [--end YYYY-MM-DD] [--format {sqlite,jsonl,both}]`
- **输出**：`.runtime/artifacts/research/<market>/emotion_research_<market>.sqlite`（与可选 `.jsonl`），包含 5 张幂等刷新表（每行强制 `CHECK (provenance = 'POINT_IN_TIME_VERIFIED')`）：
  1. `posts`：全量冻结帖（含未送审帖子、`was_llm_scored`、`routed_sector`、`native_sentiment`、互动量、`published_at`、`available_at`、`content_hash`）
  2. `scores`：SQLite 缓存中的结构化 DeepSeek 情绪、板块、反讽、置信度与短理由
  3. `daily_summary`：每日大盘与 4 大板块三轨指标与背离标记
  4. `market_anchors`：每日原始宽基/风格标的日线收盘、成交量与观测时间
  5. `apewisdom_heat`：每日 Reddit Top 300 标的提及、24h 变化、排名与板块映射
- **`[MODIFY]` [src/emotion_index/integrations/gdrive_sync.py](../src/emotion_index/integrations/gdrive_sync.py)**：将 `("artifacts/research", "artifacts/research")` 加入 `SYNC_DIRECTORIES`（排除 `.sqlite-{journal,wal,shm}`）。

#### 2. 物理隔离的历史研究回溯（`emotion-index backfill`）
- **`[NEW]` `src/emotion_index/integrations/backfill.py`** & **`src/emotion_index/app/backfill.py`**
- **CLI**：`emotion-index backfill --market {US,CN} --start YYYY-MM-DD --end YYYY-MM-DD [--score-mode {none,lexicon,deepseek}] [--max-posts-per-day 100] [--allow-peak]`
- **物理与逻辑双重硬隔离**：
  - 原始回溯仅落盘 `.runtime/data/research_backfill/<market>/<source>/<YYYY-MM-DD>.json`，**永不触碰** `.runtime/data/raw/`、`.runtime/data/ledger/` 或 `.runtime/artifacts/daily/`；
  - 分析库落盘 `.runtime/artifacts/research/<market>/backfill_<start>_<end>.sqlite`（及 `.jsonl`），SQLite 内置数据库级约束 `CHECK (provenance = 'POST_HOC_UNVERIFIED' AND point_in_time_verified = 0)`；
  - 实盘 `score` / `report` 链路完全不读取 `research_backfill/`。
- **免费公开历史源（零 AKShare、零反爬破解）**：
  - 盘面历史日线：US 用 Yahoo Finance `period1`/`period2` + Cboe `VIX_History.csv`；CN 用腾讯 `fqkline`（最长 320 交易日）；
  - 历史新闻/讨论（全量标 `POST_HOC_UNVERIFIED`）：GDELT 2.0 DOC API（免 Key，支持近 3 个月 `artlist` + `timelinetone`）、Finnhub 免费 `/api/v1/company-news`（需已有 Token，US 最长 1 年）、Hacker News Algolia 公开 API（免 Key）、可选 `--include-bluesky` 公开 Feed 历史翻页。
- **打分控费**：默认 `--score-mode lexicon`（零费用探索），可选 `none` 或 `deepseek`（复用谷值门禁 + 缓存 + 每日限额）。
- **`[MODIFY]` [src/emotion_index/app/cli.py](../src/emotion_index/app/cli.py)**：注册 `export` 与 `backfill` 子命令。
- **`[MODIFY]` 治理文档**：更新 `HANDOFF.md`、`docs/CURRENT_STATUS.md`、`docs/DECISION_LOG.md`、`README.md`、`deploy/systemd/README.md`。

#### 阶段验收标准（PR-8）
- `tests/test_research_export.py` 与 `tests/test_backfill.py` 离线全绿：验证 `export` 5 张表幂等导出、`backfill` 对 `raw/` 与 `ledger/` 零写入、`CHECK` 约束拒绝伪造 `POINT_IN_TIME_VERIFIED`、`--score-mode deepseek` 谷值门禁生效、`test_architecture.py` 全绿。

---

## 四、 跨设备恢复与统一验收命令

```powershell
# 每 PR 合入前必跑（离线单测 + 架构防乱门禁 + 冒烟幂等 + 空白检查）
$env:PYTHONDONTWRITEBYTECODE = '1'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\emotion-index.exe smoke
git diff --check
git status --short --branch
```
