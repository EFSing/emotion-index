# Emotion Index（社交媒体股市情绪指数）

用于监控社交媒体对股市情绪、计算点时（Point-in-Time）情绪指数并生成可审计离线报告的 Python 工程系统。

V1 初始化底座提供严格防乱的单向分层骨架、时点可用性校验（严防未来函数与事后热度污染）、合成样本冒烟测试与架构防回归测试。

## 1. 目录结构

```text
emotion-index/
├── AGENTS.md                   # AI/开发者防乱与架构边界铁律（首读入口）
├── HANDOFF.md                  # 跨设备恢复与当前唯一状态源（Single Source of Truth）
├── README.md                   # 项目说明与快速启动指令
├── pyproject.toml              # Python 3.12+ 包定义与 CLI 入口
├── configs/
│   └── smoke_demo.json         # 无凭证的合成社交媒体情绪样本
├── docs/
│   ├── ARCHITECTURE.md         # 7 层单向依赖契约与时点防泄漏规范
│   ├── CURRENT_STATUS.md       # 当前系统能力与已知边界
│   └── DECISION_LOG.md         # 关键架构决策日志
├── src/emotion_index/
│   ├── domain/                 # 不可变领域契约（帖子、时点、情绪分、指数快照）
│   ├── sources/                # 数据源资格、去重与 cutoff 时点可用性校验
│   ├── sentiment/              # 纯内存情绪打分与多维情绪指数聚合
│   ├── research/               # 市场时段对齐与描述性统计
│   ├── reporting/              # 只读 HTML 与 JSON 摘要投影
│   ├── integrations/           # 外部 I/O 边界（配置读取、.runtime 原子发布）
│   └── app/                    # CLI 入口与端到端编排
├── tests/
│   ├── test_architecture.py    # 模块单向无环依赖、纯计算层禁 I/O 与 Git 防脏检查
│   └── test_smoke.py           # 时点过滤、情绪指数聚合与幂等原子发布测试
└── .runtime/                   # 【Git 忽略】本地运行期产物、原始快照与缓存唯一目录
```

## 2. 快速启动与验证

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

## 3. 采集公开源

```powershell
.\.venv\Scripts\emotion-index.exe capture --market US
.\.venv\Scripts\emotion-index.exe capture --market CN
```

每轮采集输出一份 JSON 收据路径。收据按子源记录成功、限流、超时、鉴权失败、未配置和缺失等状态。原始响应保存在 `.runtime/data/raw/<market>/<platform>/<UTC 日期>.json`，解码每条 `payload_base64` 即可取得原始字节并核对 `sha256`。每条响应的 `fetched_at` 和 `available_at` 均为实际接收时刻。回放使用观察窗口的截止时刻筛选成功响应，再按帖子发布时间校验。已有平台日文件经校验后复用，响应内容、时间和失败记录随日文件保留。当天没有生成日文件的平台可以重新采集。

### 免费公开源、RSS 与盘面锚

[`configs/feeds.json`](configs/feeds.json) 配置美股 StockTwits、Bluesky、ApeWisdom、标准财经 RSS 与 A 股直连快讯。StockTwits 和 Bluesky 逐页冻结响应，遇到限流时保留成功页。StockTwits 的原生多空标签随冻结帖子回放，在打分 JSON 中以 `native_sentiment` 输出。ApeWisdom 的 Reddit 提及量、排名和 24 小时变化输出到美股报告的 `audit.apewisdom_heat`，采用截止时刻内最近一批可用快照。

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

设置 `EMOTION_INDEX_FINNHUB_TOKEN` 启用 Finnhub 免费大盘与公司新闻。美股盘面锚冻结 CNN 恐慌贪婪指数和 Yahoo Finance 日线。拥有 Finnhub 新闻情绪接口权限时，可另设 `EMOTION_INDEX_FINNHUB_SENTIMENT_ENABLED=1` 启用该接口。A 股盘面锚冻结腾讯财经的宽基和风格日线。每条行情请求独立记入收据。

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

## 4. 生成三轨日报

```powershell
.\.venv\Scripts\emotion-index.exe report --market US
.\.venv\Scripts\emotion-index.exe report --market CN
```

`report` 读取冻结数据，复用 DeepSeek 缓存与词典降级，并在 `.runtime/artifacts/daily/` 发布中文 HTML 日报与只读摘要。用 `--capture-date` 指定历史采集日，用 `--cutoff-at` 指定回放截止时刻。定时出报、邮件、Bark、Google Drive 归档与 JSON 字段约定见 [VPS 部署说明](deploy/systemd/README.md)。

`score` 和 `report` 默认每市场每天最多精选 300 条不同的同平台文本。可用 `EMOTION_INDEX_DAILY_LIMIT` 设置默认值，或用 `--daily-limit` 覆盖。同平台转载共享分数并保留各自的帖子 ID，`submitted_texts` 记录实际送审的文本数。

## 5. 导出点时研究宽表

```powershell
.\.venv\Scripts\emotion-index.exe export --market US --start 2026-11-23 --end 2026-11-27 --format both
```

`--start` 和 `--end` 是包含边界的 UTC 采集日，省略任一边界时导出该方向所有可用日期。`--format` 默认 `sqlite`，也可选 `jsonl` 或 `both`。命令只读本地实盘快照、已发布日报和实盘缓存，刷新 `.runtime/artifacts/research/<market>/emotion_research_<market>.sqlite` 或同名 JSONL。SQLite 每次刷新覆盖请求日期范围的完整结果，JSONL 每行以 `table` 标识所属表。

| 表 | 用途 |
| --- | --- |
| `posts` | 每日窗口内可见的全量冻结帖，含最早可见的同帖快照、未送审文本、原生多空标签、互动量和预路由板块 |
| `scores` | 按 `content_hash` 关联的实盘 DeepSeek 缓存结果，保留模型与提示词版本 |
| `daily_summary` | 已发布日报的大盘和四个风格板块三轨指标、合成总分与背离标记 |
| `market_anchors` | 截止时刻可见的当日宽基和风格标的收盘价、可用成交量与观测时刻 |
| `apewisdom_heat` | 独立的美股 Reddit Top 300 提及热度、24 小时变化、排名和板块 |

有日报时采用其观察窗口和截止时刻，否则采用 UTC 采集日窗口，今天的窗口截止于运行时刻。同帖保留最早可见的快照，并按 `window_start <= published_at <= available_at <= cutoff_at` 筛选。所有表强制 `POINT_IN_TIME_VERIFIED`。`was_llm_scored` 表示导出时已有同内容的实盘缓存分数。缓存缺少打分时间戳，历史日报结果以已冻结的 `daily_summary` 为准。

## 6. 回溯探索样本

```powershell
.\.venv\Scripts\emotion-index.exe backfill --market US --start 2026-11-23 --end 2026-11-27 --include-bluesky
.\.venv\Scripts\emotion-index.exe backfill --market CN --start 2026-11-23 --end 2026-11-27 --score-mode none
```

回溯原始响应及 SHA-256 收据写在 `.runtime/data/research_backfill/<market>/<source>/<请求起始日>.json`。分析结果写入 `.runtime/artifacts/research/<market>/backfill_<start>_<end>.sqlite` 及同名 JSONL，所有表强制 `POST_HOC_UNVERIFIED` 和 `point_in_time_verified=0`。UTC 日期包含两端，回溯正文、事后互动量和 GDELT 首次见到文章的时间仅用于探索。分析库的 `source_status` 记录限流、缺配置和其他请求结果。

美股用 Yahoo Finance 与 Cboe 日线，A 股用腾讯日线。两市场查询 GDELT 2.0 近三个月的文章和情绪时间线，以及 HN Algolia 历史讨论。美股可用 `EMOTION_INDEX_FINNHUB_TOKEN` 查询近一年的公司新闻，并用 `--include-bluesky` 增加公开财经 Feed 的有限分页样本。各源可返回的条数、日期和分页深度决定覆盖范围。

默认 `--score-mode lexicon`，`none` 仅收集文本，`--max-posts-per-day` 默认每天打分 100 条不同文本，超额原文照常入库。`deepseek` 复用实盘谷值门禁、批量请求和 `EMOTION_INDEX_DAILY_LIMIT` 计费日每市场配额，结果写入各市场回溯目录的独立缓存。只有显式传入 `--allow-peak` 才能在高峰时段发起付费请求。
