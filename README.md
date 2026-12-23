# Emotion Index（社交媒体股市情绪指数）

用于监控美股（`US`）与 A 股（`CN`）社交媒体股市情绪、计算点时（Point-in-Time）三轨情绪指数并生成可审计离线中文日报与研究宽表的 Python 3.12+ 工程系统（零新增第三方运行时依赖，严禁引入 `akshare`）。

## 1. 当前进度与云端状态

- **仓库与主分支**：[`EFSing/emotion-index`](https://github.com/EFSing/emotion-index)，默认主分支 `main`，当前里程碑为 `V2_1_PR_8_MERGED`（V1 防乱底座、V2 PR-1 ～ PR-4 与 V2.1 Phase 0 / PR-5 ～ PR-8 均已合入 `main`）。
- **云端 CI（GitHub Actions）**：[`.github/workflows/ci.yml`](.github/workflows/ci.yml) 在每次 `push` 与 `pull_request` 上运行 Ubuntu（Python 3.12 / 3.13）与 Windows（Python 3.12）矩阵，自动校验全量单测、7 层单向无环架构门禁、`emotion-index smoke` 幂等发布与 `git diff --check`（`main` 基线 `077ef42` 已通过）。
- **云端 VPS 与归档能力**：代码与模板已就绪，包含双市场 `systemd` 盘中多批次采集与收盘出报定时服务、SMTP 邮件与 Bark 告警、以及基于 `rclone` 的 Google Drive `EmotionIndex/` 增量云端归档（详见第 9 节与 [VPS 部署说明](deploy/systemd/README.md)，待工作日实盘干跑验证后启用）。
- **完整台账与设计文档**：[AGENTS.md](AGENTS.md)（开发与防乱铁律）、[HANDOFF.md](HANDOFF.md)（里程碑台账与恢复入口）、[docs/CURRENT_STATUS.md](docs/CURRENT_STATUS.md)、[docs/SPEC_V2.md](docs/SPEC_V2.md)、[docs/PLAN_V2_1_DATA_EXPANSION.md](docs/PLAN_V2_1_DATA_EXPANSION.md) 与 [docs/DECISION_LOG.md](docs/DECISION_LOG.md)。

## 2. 核心架构与功能特性

- **双市场与四大对称风格板块**：严格隔离 `US` 与 `CN` 情绪池；围绕大盘（`BROAD_MARKET`）与 `TECH_GROWTH`（科技成长）、`CYCLICAL_FINANCE`（顺周期与金融）、`DEFENSIVE_DIVIDEND`（防御红利）、`HIGH_BETA_THEME`（高弹性题材与小盘）计算分板块温度与占比。
- **点时（Point-in-Time）防未来泄漏**：所有实盘帖子强制校验 `window_start <= published_at <= available_at <= cutoff_at`，晚于截止时刻的记录进入延迟诊断计数；隔离回溯产物强制标记 `POST_HOC_UNVERIFIED` 且物理隔离于 `.runtime/data/research_backfill/`。
- **三轨指标与背离警示**：
  - **轨① 社交文本极性指数（`0–100`）**：按 [`configs/weights.json`](configs/weights.json) 加权聚合（`US`：`stocktwits 0.25 / us_news 0.25 / bluesky 0.20 / chinese_news 0.15 / xueqiu 0.15`；`CN`：`cls 0.30 / chinese_news 0.35 / xueqiu 0.25 / jisilu 0.10`）；缺源时自动重归一化，存在小红书校准源时分别按 `30%`（`US`）与 `40%`（`CN`）重缩放。
  - **轨② 讨论声量热度（`volume_zscore_20d`）**：读取跨进程文件锁保护的 JSONL 历史账本计算近 20 日声量 Z-Score（历史不足时输出 `WARMUP`）。
  - **轨③ 客观盘面情绪锚（`market_anchor`）**：美股使用 CNN Fear & Greed、`^VIX`（含 Cboe 日线回退）与 Yahoo Finance 风格日线；A 股使用腾讯财经宽基与风格量价日线。结合三轨状态自动识别过热/恐慌背离与极端情绪警示。
- **DeepSeek 谷值门禁与双分层精选**：默认使用 `deepseek-flash` 非思考 JSON 模式，强制北京时间工作日高峰时段拦截，配合 SQLite 内容哈希持久化缓存、同平台同文指纹去重共享、风格板块保底配额（默认每日每市场 `500` 条，四个风格板块各保底 `35` 条）及 `DEGRADED_LEXICON` 双语词典透明降级。

## 3. 目录结构

```text
emotion-index/
├── .github/workflows/ci.yml        # 云端跨平台 CI（Ubuntu 3.12/3.13 + Windows 3.12）
├── AGENTS.md                       # AI/开发者防乱与架构边界铁律（首读入口）
├── HANDOFF.md                      # 跨设备恢复、里程碑台账与当前唯一状态源
├── README.md                       # 项目说明与 CLI / 云端部署入口
├── pyproject.toml                  # Python 3.12+ 无第三方依赖包定义与 CLI 入口
├── configs/
│   ├── feeds.json                  # 美股/A 股免费公开源与有界分页配置
│   ├── sectors.json                # 双市场大盘与四大风格板块代表标的
│   ├── sector_keywords.json        # 双市场中英文板块预路由关键词词表
│   ├── weights.json                # 双市场自动平台权重与小红书高权重配置
│   └── smoke_demo.json             # 无凭证的合成社交媒体情绪样本
├── deploy/systemd/                 # VPS 盘中采集、收盘出报 systemd 服务与定时器模板
├── docs/
│   ├── ARCHITECTURE.md             # 7 层单向依赖契约与时点防泄漏规范
│   ├── CURRENT_STATUS.md           # 当前系统能力与阶段进度
│   ├── DECISION_LOG.md             # 关键架构决策日志
│   ├── SPEC_V2.md                  # V2 双市场三轨情绪指数工程规格书
│   └── PLAN_V2_1_DATA_EXPANSION.md # V2.1 数据扩容与研究分析定稿计划
├── src/emotion_index/
│   ├── domain/                     # 不可变领域契约（帖子、时点、盘面锚、账本、市场枚举）
│   ├── sources/                    # 数据源白名单、板块预路由与 cutoff 时点可用性校验
│   ├── sentiment/                  # 纯内存双语词典打分、平台加权与指数聚合
│   ├── research/                   # 三轨合成、盘面锚归一化、背离判断与审计投影
│   ├── reporting/                  # 零外部资源中文 HTML 日报与只读 JSON 摘要渲染
│   ├── integrations/               # 唯一 I/O 边界（公开源抓取、DeepSeek、缓存、账本、通知、rclone、export/backfill）
│   └── app/                        # CLI 入口（smoke/capture/score/report/export/backfill）与端到端编排
├── tests/
│   ├── test_architecture.py        # 7 层单向无环、纯计算层禁 I/O/时钟、禁 akshare 与 Git 防脏检查
│   ├── test_smoke.py               # 时点过滤、情绪指数聚合与幂等原子发布测试
│   ├── test_market_index.py        # 双市场权重重归一化、板块路由与三轨背离引擎测试
│   ├── test_capture.py             # 多批次不可变采集、翻页限流、盘面锚与 XHS Inbox 测试
│   ├── test_scoring.py             # 谷值门禁、同文去重缓存、双分层配额与词典降级测试
│   ├── test_daily_report.py        # 日报原子两阶段发布、账本、SMTP/Bark 与 rclone 归档测试
│   ├── test_research_export.py     # 五张 POINT_IN_TIME_VERIFIED 研究宽表导出测试
│   └── test_backfill.py            # 物理隔离回溯、POST_HOC_UNVERIFIED 约束与共用配额测试
└── .runtime/                       # 【Git 忽略】本地运行期产物、原始快照、账本、研究库与缓存唯一目录
```

## 4. 快速启动与验证

需要 Git 和 Python 3.12 或更高版本（可直接使用本机 Python 3.12+ 或通过 `uv` 托管环境）。

### Windows PowerShell

```powershell
cd <path-to>\emotion-index
# 标准 venv（或使用 uv: uv venv .venv --python 3.12 && uv pip install --python .\.venv\Scripts\python.exe -e .）
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-cache-dir -e .
$env:PYTHONDONTWRITEBYTECODE = '1'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\emotion-index.exe smoke
```

### macOS / Linux

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --no-cache-dir -e .
export PYTHONDONTWRITEBYTECODE=1
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/emotion-index smoke
```

运行 `emotion-index smoke` 后，将在 `.runtime/artifacts/smoke/EMOTION_US_2026-11-27_pre_open.html` 生成自包含离线报告。相同输入与渲染版本重复执行将幂等复用同一产物。

## 5. 采集公开源（`capture`）

```powershell
# 单日单文件模式（默认）
.\.venv\Scripts\emotion-index.exe capture --market US
.\.venv\Scripts\emotion-index.exe capture --market CN

# 盘中多批次不可变追加模式（可配合 --scope social|anchors|all 与 --current-session）
.\.venv\Scripts\emotion-index.exe capture --market CN --append --scope social
.\.venv\Scripts\emotion-index.exe capture --market US --append --scope all --current-session
```

每轮采集输出一份 JSON 收据路径，按子源记录成功、限流、超时、鉴权失败、未配置和缺失等状态，零 DeepSeek 调用。原始响应保存在 `.runtime/data/raw/<market>/<platform>/<UTC 日期>.json`（单日模式）或 `.runtime/data/raw/<market>/<platform>/<UTC 日期>/<HHMMSSZ>_<hex8>.json`（`--append` 不可变批次模式），解码每条 `payload_base64` 即可取得原始字节并核对 `sha256`。每条响应的 `fetched_at` 和 `available_at` 均为实际接收时刻；回放支持跨 UTC 日扫描并在同帖多批次时保留最早可见快照。

### 免费公开源、RSS 与盘面锚

[`configs/feeds.json`](configs/feeds.json) 配置美股 StockTwits（20 标的 + 有界翻页）、Bluesky（多作者公开财经流 + `cursor` 翻页）、ApeWisdom（最多 3 页）、标准财经 RSS 与 A 股直连 7×24 快讯（华尔街见闻、新浪财经、东方财富）。StockTwits 和 Bluesky 逐页冻结响应，遇到限流时保留成功页。StockTwits 的原生多空标签随冻结帖子回放，在打分 JSON 中以 `native_sentiment` 输出。ApeWisdom 的 Reddit 提及量、排名和 24 小时变化输出到美股报告的 `audit.apewisdom_heat`，采用截止时刻内最近一批可用快照。

设置 `EMOTION_INDEX_RSSHUB_BASE_URL` 可启用两个市场各自的默认路由。可用 `EMOTION_INDEX_RSS_<市场>_<路由>_URL` 覆盖对应路由，多个 URL 用逗号或换行分隔。显式 URL 可使用同前缀的 `_COOKIE`。雪球上游会话由 RSSHub 实例的 `XUEQIU_COOKIES` 配置管理。

| 路由变量名 | 市场 | URL 示例路径 |
| --- | --- | --- |
| `XUEQIU` | US、CN | `/xueqiu/hots` |
| `XUEQIU_USER` | US、CN | `/xueqiu/user/<id>` |
| `CLS` | US、CN | `/cls/telegraph` |
| `WALLSTREETCN` | US、CN | `/wallstreetcn/news/global` |
| `JIN10` | US、CN | `/jin10/telegraph` |
| `SINA` | CN | `/sina/news/roll` |
| `GELONGHUI` | CN | `/gelonghui/live` |
| `JISILU` | CN | 自托管实例中可用的免登集思录 RSS 路由 |

设置 `EMOTION_INDEX_FINNHUB_TOKEN` 启用 Finnhub 免费大盘与公司新闻。美股盘面锚冻结 CNN 恐慌贪婪指数（需配置授权地址 `EMOTION_INDEX_CNN_FEAR_GREED_URL`）和 Yahoo Finance / Cboe VIX 日线。拥有 Finnhub 新闻情绪接口权限时，可另设 `EMOTION_INDEX_FINNHUB_SENTIMENT_ENABLED=1` 启用该接口。A 股盘面锚冻结腾讯财经的宽基和风格日线。每条行情请求独立记入收据。

### 小红书 Inbox

将合规导出的 UTF-8 JSON 文件放入 `.runtime/inbox/xhs/`。每个文件只包含一个市场，其他市场的采集会跳过该文件。如下为最小样例。

```json
{
  "market": "CN",
  "posts": [
    {
      "post_id": "example-1",
      "published_at": "2026-11-27T06:00:00Z",
      "text": "沪深300收盘观察",
      "tickers": ["000300.SH"]
    }
  ]
}
```

`published_at` 必须含时区。可选字段包括 `author_id`、`tickers`、`available_at` 和非负整数 `likes`、`replies`、`reposts`。实际导入时刻用于回放，文件中声明的 `available_at` 必须处于发布时间与导入时刻之间。缺失小红书样本时，收据标记 `XHS_NOT_PROVIDED`。

## 6. 打分与生成三轨日报（`score` / `report`）

```powershell
# 仅执行精选与 DeepSeek/词典打分，输出 JSON 审计结果
.\.venv\Scripts\emotion-index.exe score --market US

# 端到端生成三轨 HTML 日报与只读摘要（支持 --notify / --sync / --dry-run / --prune-raw）
.\.venv\Scripts\emotion-index.exe report --market US
.\.venv\Scripts\emotion-index.exe report --market CN

# 生成美东周日晚间开盘前瞻
.\.venv\Scripts\emotion-index.exe report --market US --session weekend
```

- **DeepSeek 谷值门禁与降级**：读取 `DEEPSEEK_API_KEY` 与可选 `EMOTION_INDEX_DEEPSEEK_HOLIDAYS`（逗号分隔 ISO 日期，追加至内置年度中国法定节假日表；已内置 2027 年 18 个法定节假日工作日）。北京时间工作日 `09:00–12:00` 与 `14:00–18:00` 默认拦截付费请求，可在谷值窗口重跑或显式传入 `--allow-peak`。API 不可用或重试 2 次后失败时自动回退至 `bilingual_lexicon_v1` 并标注 `DEGRADED_LEXICON`。
- **预路由、去重与双分层配额**：先按 [`configs/sector_keywords.json`](configs/sector_keywords.json) 与标的映射预路由板块，再按同平台归一化文本指纹折叠转载并共享缓存分数。可通过 `EMOTION_INDEX_DAILY_LIMIT` 或 `--daily-limit` 覆盖默认配额，板块保底槽位随之缩放。剩余名额按平台有效权重分配，`submitted_texts` 记录实际送审文本数。
- **交易日报**：`report` 在 `.runtime/artifacts/daily/` 下先写 `EMOTION_<market>_<YYYY-MM-DD>_close.html` 和交易日账本，再原子发布 `emotion_summary_<market>_<YYYY-MM-DD>.json`（`schema_version=2`）。报告的 `--capture-date` 使用交易所当地日期，可配合 `--cutoff-at` 和 `--window-start` 回放指定窗口。
- **周日晚间开盘前瞻**：`capture` 和 `report` 支持 `--session weekend`，搭配 `--current-session` 时仅在交易所当地周日运行。周末采集仅抓取社交数据，报告展示文本极性和近 20 个交易日声量对照。HTML 与 JSON 使用 `_weekend` 后缀，交易日账本仅用于读取历史。

## 7. 导出点时研究宽表（`export`）

```powershell
.\.venv\Scripts\emotion-index.exe export --market US --start 2026-11-23 --end 2026-11-27 --format both
```

`--start` 和 `--end` 包含边界，省略任一边界时导出该方向所有可用日期。已发布报告使用交易所当地日期，其余日期使用 UTC 采集日。`--format` 默认 `sqlite`，也可选 `jsonl` 或 `both`。命令只读本地实盘快照、已发布报告和实盘缓存，刷新 `.runtime/artifacts/research/<market>/emotion_research_<market>.sqlite` 或同名 JSONL。SQLite 每次刷新覆盖请求日期范围的完整结果，JSONL 每行以 `table` 标识所属表。

| 表 | 用途 |
| --- | --- |
| `posts` | 每日窗口内可见的全量冻结帖，含最早可见的同帖快照、未送审文本、原生多空标签、互动量和预路由板块 |
| `scores` | 按 `content_hash` 关联的实盘 DeepSeek 缓存结果，保留模型与提示词版本 |
| `daily_summary` | 已发布报告的大盘和四个风格板块指标与告警，`session` 标识 `close` 或 `weekend`，同日优先 `close` |
| `market_anchors` | 截止时刻可见的当日宽基和风格标的收盘价、可用成交量与观测时刻 |
| `apewisdom_heat` | 独立的美股 Reddit Top 300 提及热度、24 小时变化、排名和板块 |

有日报时采用其观察窗口和截止时刻，否则采用 UTC 采集日窗口，今天的窗口截止于运行时刻。同帖保留最早可见的快照，并按 `window_start <= published_at <= available_at <= cutoff_at` 筛选。所有表强制 `POINT_IN_TIME_VERIFIED`。`was_llm_scored` 表示导出时已有同内容的实盘缓存分数。缓存缺少打分时间戳，历史日报结果以已冻结的 `daily_summary` 为准。

## 8. 回溯探索样本（`backfill`）

```powershell
.\.venv\Scripts\emotion-index.exe backfill --market US --start 2026-11-23 --end 2026-11-27 --include-bluesky
.\.venv\Scripts\emotion-index.exe backfill --market CN --start 2026-11-23 --end 2026-11-27 --score-mode none
```

回溯原始响应及 SHA-256 收据写在 `.runtime/data/research_backfill/<market>/<source>/<请求起始日>.json`。分析结果写入 `.runtime/artifacts/research/<market>/backfill_<start>_<end>.sqlite` 及同名 JSONL，所有表强制 `POST_HOC_UNVERIFIED` 和 `point_in_time_verified=0`。UTC 日期包含两端，回溯正文、事后互动量和 GDELT 首次见到文章的时间仅用于探索。分析库的 `source_status` 记录限流、缺配置和其他请求结果。

美股用 Yahoo Finance 与 Cboe 日线，A 股用腾讯日线。两市场查询 GDELT 2.0 近三个月的文章和情绪时间线，以及 HN Algolia 历史讨论。美股可用 `EMOTION_INDEX_FINNHUB_TOKEN` 查询近一年的公司新闻，并用 `--include-bluesky` 增加公开财经 Feed 的有限分页样本。各源可返回的条数、日期和分页深度决定覆盖范围。

默认 `--score-mode lexicon`，`none` 仅收集文本，`--max-posts-per-day` 默认每天打分 100 条不同文本，超额原文照常入库。`deepseek` 复用实盘谷值门禁、批量请求和 `EMOTION_INDEX_DAILY_LIMIT` 计费日每市场配额，结果写入各市场回溯目录的独立缓存。只有显式传入 `--allow-peak` 才能在高峰时段发起付费请求。

## 9. 云端部署、定时调度与 Google Drive 归档

生产云端运维模板位于 `deploy/systemd/`，通过 `flock` 互斥锁协调双市场盘中采集、谷值出报、消息推送与云端归档（完整安装与环境变量说明见 [VPS 部署说明](deploy/systemd/README.md)）：

| 服务 | 调度时段 | 执行动作 |
| --- | --- | --- |
| `emotion-index-cn-intraday` | 北京周一至周五 08:15、09:30、11:35、13:30、15:05、18:30、20:30 | 追加盘前、盘中和晚间社交批次 |
| `emotion-index-cn-capture` | 北京周一至周五 16:00 | 冻结盘面锚与收盘社交批次 |
| `emotion-index-cn-report` | 北京周一至周五 22:30 | 追加终批社交采集并出交易日报 |
| `emotion-index-cn-weekend-capture` | 北京周日 12:00、16:00、19:30 | 追加周日社交批次 |
| `emotion-index-cn-weekend-report` | 北京周日 22:30 | 追加终批社交采集并出周日晚间报告 |
| `emotion-index-us-intraday` | 美东周一至周五 07:00、09:30、12:30、15:30、18:45、22:30 | 追加盘前、盘中和晚间社交批次 |
| `emotion-index-us-capture` | 美东周一至周五 17:30 | 冻结盘面锚与收盘社交批次 |
| `emotion-index-us-daily` | 北京周二至周六 08:30 | 追加终批社交采集并出美东前一交易日的报告 |
| `emotion-index-us-weekend-capture` | 美东周日 12:00、16:00、18:45 | 追加周日社交批次 |
| `emotion-index-us-weekend-report` | 北京周一 08:30 | 追加终批社交采集并出美东周日晚间报告 |

美股 08:30 北京时间出报对应前一日 19:30 EST 或 20:30 EDT。快照按 UTC 日期存储，报告按美东当地日期归属，回放跨 UTC 零点合并相关批次。所有定时任务遵守 DeepSeek 谷值门禁。

- **通知投递**：配置 SMTP 环境变量后随日报发送中文摘要与 HTML 附件；配置 `EMOTION_INDEX_BARK_KEY` 后，在 `EXTREME_EUPHORIA_WARNING`、`EXTREME_CAPITULATION_ALERT`、`DEGRADED_LEXICON` 与 `XUEQIU_UNAUTHORIZED` 时触发 Bark 实时告警。
- **Google Drive 云端归档**：`--sync` 通过 `rclone copy` 将 `.runtime/` 下的 `data/raw`、`data/ledger`、`artifacts/daily`、`artifacts/research`、`cache` 增量同步至 `<remote>:EmotionIndex/`（自动排除 `.sqlite-{journal,wal,shm}` 与临时文件）；配合 `--prune-raw` 仅在全部目录同步成功后清理本地超过 60 个 UTC 日的原始快照与收据，本地回溯原始抓包 `.runtime/data/research_backfill/` 保留在本机。
