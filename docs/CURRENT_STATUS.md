# 当前状态（CURRENT STATUS）

恢复基线为远端 `main` 分支。合并历史与当前下一步行动见 [HANDOFF.md](../HANDOFF.md)。

## V1 工程初始化与防乱底座

- **目录与命名规范化**：已将本地项目路径统一为 `D:\ChatGPT\projects\emotion-index`（清理了原文件夹名中的零宽不可见字符与空格），并与 GitHub 远端仓库 `EFSing/emotion-index` 建立同步。
- **7 层单向模块化单体**：已建立 `src/emotion_index/` 下的 `domain`、`sources`、`sentiment`、`research`、`reporting`、`integrations`、`app` 七层结构，纯计算层与外部 I/O 严格隔离。
- **时点防泄漏与合成冒烟流水线**：
  - `emotion-index smoke` 读取 `configs/smoke_demo.json` 中的合成社交媒体样本，校验 `published_at` 与 `available_at` 相对窗口 `cutoff_at` 的可用性，自动剔除未来可见（late capture）记录并统计诊断缺口。
  - 计算 `[-1.0, +1.0]` 归一化净情绪值与 `[0.0, 100.0]` 情绪指数刻度（`EXTREME_FEAR`、`FEAR`、`NEUTRAL`、`GREED`、`EXTREME_GREED`），并在 `.runtime/artifacts/smoke/` 下原子发布自包含中文 HTML 报告。
- **自动化防乱测试与跨平台 CI**：
  - `tests/test_architecture.py` 静态校验 AST import 方向、无环拓扑、纯计算层禁用文件/网络 I/O 以及 Git 仓库零运行垃圾与零密钥泄漏。
  - `.github/workflows/ci.yml` 覆盖 Ubuntu（Python 3.12 / 3.13）与 Windows（Python 3.12）自动化测试及 `git diff --check`。

## V2 PR-1：双市场核心契约与三轨纯内存引擎（已合入 `main`）

- **配置与领域契约**：新增 `configs/weights.json`、`configs/sectors.json` 与 `src/emotion_index/domain/market.py`，严格隔离 `US` / `CN` 双市场，固化 4 大对称风格板块、`EmotionState`、三轨输出与背离枚举。
- **时点筛选与文本加权聚合**：扩展 `src/emotion_index/sources/filter.py`（板块路由、按市场与平台配置交集筛选）与 `src/emotion_index/sentiment/market.py`（缺源自动重归一化、小红书高权重 30%/40% 自动缩放与 `XHS_NOT_PROVIDED` / `XHS_NOT_SCORED` 标记）。
- **三轨聚合与背离引擎**：新增 `src/emotion_index/research/three_track.py` 与 `tests/test_market_index.py`，实现近 20 日声量 Z-Score（含 `WARMUP` / `ZERO_VARIANCE`）、客观盘面锚时点接入与 4 条背离/极端警示规则。

## V2 PR-2：免费公开数据源适配器与原始快照冻结（已合入 `main`）

- **免费公开源与小红书插件位**：新增 `src/emotion_index/integrations/providers/`（`apewisdom.py`、`bluesky.py`、`stocktwits.py`、`rss_feeds.py`、`us_anchor.py`、`cn_anchor.py`、`xhs_inbox.py`、`http.py`）与 `integrations/capture.py`。
- **原子冻结与故障隔离**：`emotion-index capture --market US|CN` 仅采集与冻结原始字节（零 DeepSeek 调用），按 `.runtime/data/raw/<market>/<platform>/<UTC日期>.json` 原子落盘并校验 SHA-256 与 `fetched_at`/`available_at`；单源失败不拖垮整轮，全失败平台不锁死当日重试机会。
- **架构门禁强化**：`tests/test_architecture.py` 新增全仓库禁 `akshare` 导入与依赖声明门禁，并加强纯计算层禁系统时钟调用校验。

## V2 PR-3：DeepSeek 谷值门禁打分、缓存与双语降级（已合入 `main`）

- **谷值门禁与批量客户端**：新增 `src/emotion_index/integrations/deepseek_client.py`，强制北京时间工作日高峰拦截（支持 `--allow-peak` 与 `EMOTION_INDEX_DEEPSEEK_HOLIDAYS`），使用 `deepseek-flash` 非思考 JSON 模式、20–30 条打包、严格 Schema 校验与最多 2 次重试。
- **缓存、配额与降级**：新增 `integrations/score_cache.py`（SQLite 内容哈希持久化缓存 + 并发每日每市场 Top-100 配额预占）与纯内存 `sentiment/bilingual_lexicon.py`（`DEGRADED_LEXICON` 透明降级）。
- **冻结快照解析与 `score` 子命令**：新增 `integrations/frozen_posts.py` 与 `app/scoring.py`，按平台有效权重分层精选 Top-N 帖子防止 RSS 源被高点赞源饿死，提供 `emotion-index score --market US|CN`。

## V2 PR-4：三轨中文日报、历史账本与 VPS 交付部署（已合入 `main`）

- **客观盘面情绪锚与端到端出报**：新增 `domain/anchor.py`、`integrations/frozen_anchors.py`、`research/market_anchor.py` 与 `app/daily_report.py`，提供 `emotion-index report --market US|CN` 端到端链路，支持两阶段原子发布与中断恢复，并接入 DeepSeek 板块分类结果。
- **历史账本与自包含日报**：新增 `domain/ledger.py`、`integrations/ledger.py`（跨进程文件锁 + 按交易日幂等 JSONL 账本）与 `reporting/html_report.py` V2 三轨中文离线 HTML 日报（零外部资源、内联 SVG 趋势图、四大板块温度表、背离警示、JSON 审计区）及只读 `emotion_summary_<market>_<YYYY-MM-DD>.json` 契约。
- **通知、归档与定时模板**：新增 `integrations/notifier.py`（SMTP 邮件 + Bark 4 类核心告警）、`integrations/gdrive_sync.py`（rclone 增量归档至 `EmotionIndex/` + 成功后 60 天本地 raw 清理）与 `deploy/systemd/` 定时服务模板及部署手册。

## V2 实盘兼容性修复与 V2.1 数据扩容规划

- **Phase 0 已合入 `main`**（快进至 `61f5c65`）：
  - 将 DeepSeek 打分模型切换至现役 `deepseek-flash`（禁用思考模式），修复腾讯前复权日线接口兼容，迁移 Bluesky 至官方多作者公开 Feed（`app.bsky.feed.getFeed`），并为美股 VIX 增补官方 Cboe 历史 CSV 回退通道。
  - 完成跨设备路径规范化（`AGENTS.md`、`HANDOFF.md`、`README.md` 去除单机硬编码路径，兼容 `uv` 与标准 `venv`）。
- **实盘验收暴露的数据量瓶颈与 V2.1 方案定稿**：
  - `2026-11-29` 实盘验收暴露单日单次冻结丢盘中流、无翻页/覆盖面窄、ApeWisdom 占权却被跳过、板块预路由仅认代码、Top-100 无板块保底（防御红利板块 US 0 条 / CN 1 条）及缺少研究导出与历史探索样本等问题。
  - 已完成 [docs/PLAN_V2_1_DATA_EXPANSION.md](PLAN_V2_1_DATA_EXPANSION.md) 定稿（Phase 0 收口 + PR-5 ～ PR-8）。

## V2.1 PR-6：免费公开数据源与有界分页（已合入 `main`）

- [源配置](../configs/feeds.json) 支持分别配置双市场来源、RSSHub 默认路由及原有环境变量的多 URL 覆盖。美股接入标准财经 RSS 和 Finnhub 免费新闻，A 股接入华尔街见闻、新浪财经和东方财富 7×24 快讯。
- StockTwits 和 Bluesky 有界翻页，发生限流时保留成功页。StockTwits 原生多空标签随帖回放。ApeWisdom 汇总最多三页，以 `audit.apewisdom_heat` 输出独立热度，并已从[文本权重](../configs/weights.json)移出。
- 离线验收覆盖分页限流、新源解析、时点回放和双市场日报。公开端点抽查时，MarketWatch MarketPulse 的最新条目为 2025 年 7 月 3 日。工作日实盘验收仍安排在 PR-8 完成后。

## V2.1 PR-7 板块预路由与双分层配额（已合入 `main`）

- 双市场使用 [中英文关键词配置](../configs/sector_keywords.json)。精确代码命中唯一非宽基板块时优先采用，否则按文本关键词匹配。关键词跨板块命中或无命中时回落到 `BROAD_MARKET`。
- PR-7 合入时，`score` 与 `report` 的默认配额为每日每市场 300 条，四个风格板块各预留 20 条。优先级为 `--daily-limit`、`EMOTION_INDEX_DAILY_LIMIT`、代码默认值。同平台同文先折叠为代表，打分后共享结果，剩余槽位按平台有效权重分配。
- 日报 `audit.scoring` 新增 `sector_pre_routed_counts`、`deduplicated_same_text_count` 和 `native_sentiment_counts`。离线验收覆盖中英文路由冲突、小配额保底、同文缓存复用和配额耗尽。

## V2.1 PR-8 研究导出与隔离回溯（已合入 `main`）

- `export` 从已校验快照、实盘评分缓存和已发布日报刷新五张 `POINT_IN_TIME_VERIFIED` 宽表。研究输出随 Google Drive 归档，排除 SQLite sidecar。
- `backfill` 支持双市场历史日线和免费公开新闻及讨论。原始响应和 DeepSeek 结果缓存位于 `.runtime/data/research_backfill/<market>/`，研究分析库强制标记 `POST_HOC_UNVERIFIED`。默认词典评分，DeepSeek 模式共用谷值门禁与计费日的每市场配额。
- 离线回归覆盖五表刷新、超额帖子、发布时间下界和截止时刻、日线与 GDELT 情绪时间线主键去重、双向来源隔离、源适配与部分限流、SQLite 约束、DeepSeek 门禁和共用配额。

## 扩展采集与周日晚间报告（已合入 `main`）

- [PR #1](https://github.com/EFSing/emotion-index/pull/1) 已于 2026-12-02 合入 `main`（`02bc6cd`），Ubuntu 与 Windows CI 均通过。

- 交易日增加盘前和晚间社交批次。盘面锚仍在北京时间 16:00 和美东 17:30 冻结。交易日报追加终批社交采集后出报，A 股为北京工作日 22:30，美股为北京周二至周六 08:30。
- 周日增补社交采集。A 股在北京周日 22:30、美股在北京周一 08:30 各发布独立的 `_weekend` HTML 与 JSON。周末报告只读交易日账本，用最近 20 个交易日对照声量。
- 交易所当地日期用于报告和采集收据归属，原始批次仍按 UTC 存储。美东时区优先使用系统 IANA 时区，在缺少时区数据的 Windows 环境下使用标准库 DST 回退。
- DeepSeek 默认配额升至每日每市场 500 条，四个风格板块各保底 35 条。研究导出新增 `daily_summary.session`，同日优先使用交易日报。

## 当前所处阶段与待推进事项

- `main` 阶段为 `EXTENDED_CAPTURE_AND_WEEKEND_REPORT_MERGED`。10 组定时模板及安装验证命令见 [VPS 部署手册](../deploy/systemd/README.md)，实际启用状态与下次触发时间以 VPS 的 `systemctl list-timers 'emotion-index-*'` 为准。

## 抖音开放 CLI 与双市场核心情绪样本扩容

- 功能分支新增按市场关键词搜索抖音视频和采集高赞视频的首屏评论。抖音默认关闭，启用时按采集时刻冻结快照，评论快照去除 HTTP 追踪头。日报显示抖音来源和登录失效状态，已配置 Bark 时同步提醒。
- 抖音占 US 自动权重 10%、CN 自动权重 15%。缺源时按可用样本重算。雪球讨论路由扩至 CN 19 条、US 12 条，StockTwits 扩至 30 个标的，Finnhub 公司新闻扩至 10 个标的。板块代码和关键词补齐光模块、存储芯片、算力、券商资源、红利与高弹性题材。详见 [源配置](../configs/feeds.json)、[权重](../configs/weights.json) 和 [板块关键词](../configs/sector_keywords.json)。
