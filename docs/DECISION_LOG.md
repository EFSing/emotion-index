# 关键架构决策日志（DECISION LOG）

## 2026-11-27 · 项目初始化、目录防乱与时点防泄漏契约

### 背景
新建社交媒体股市情绪监控项目时，需从源头避免历史项目中曾出现的多工作树并列、运行产物与缓存散落、Windows/Linux 换行符污染，以及社交媒体回测中最易发生的“事后抓取/事后互动量回填导致未来信息泄漏”问题。

### 决策
1. **目录与仓库规范化**：
   - 将原含零宽字符（`U+200C`）与空格的目录名规范化为 `D:\ChatGPT\projects\emotion-index`，远端 GitHub 仓库命名为 `EFSing/emotion-index`，默认主分支为 `main`，虚拟环境固定为项目内 `.venv`。
2. **单向分层与纯计算隔离**：
   - 采用 `src/emotion_index/` 7 层模块化单体（`domain`、`sources`、`sentiment`、`research`、`reporting`、`integrations`、`app`）。
   - 所有外部文件/网络 I/O 收敛于 `integrations`，纯计算层仅接收不可变领域对象，并由 `tests/test_architecture.py` 通过 AST 静态测试强制门禁。
3. **双时间戳与决策截止（`cutoff_at`）强制校验**：
   - 每条社交帖子快照必须同时携带平台发布时间 `published_at` 与实际可见/采集时间 `available_at`。
   - 观察窗口显式指定 `window_start` 与 `cutoff_at`；凡 `available_at > cutoff_at` 的记录一律进入延迟未就绪诊断计数（`late_unavailable_count`），禁止参与当期情绪指数计算。
4. **运行产物唯一容器（`.runtime/`）与原子发布**：
   - 所有原始采集数据、缓存与生成报告均限制在 `.runtime/` 目录内并通过 `.gitignore` 与架构测试双重锁定。
   - 报告输出采用临时文件写入 + SHA-256 校验原子发布，保证相同输入幂等复用、不同内容冲突显式拒绝。

## 2026-11-27 · V2 双市场三轨情绪指数与零新增付费任务书冻结

详见完整任务书 [docs/SPEC_V2.md](SPEC_V2.md)，关键拍板结论如下：
1. **双市场与 4 大对称风格板块**：严格隔离 `US` 与 `CN` 情绪池；聚焦大盘整体情绪 + 4 大宏观风格板块（`TECH_GROWTH`、`CYCLICAL_FINANCE`、`DEFENSIVE_DIVIDEND`、`HIGH_BETA_THEME`），不做全市场个股撒网。
2. **零新增付费数据源与明文禁用 `akshare`**：严禁引入 `akshare`；全面采用官方免费公开 API（ApeWisdom / Bluesky / StockTwits / Finnhub / CNN Fear & Greed）、VPS 自托管 RSSHub（雪球 `/xueqiu/hots`、财联社、华尔街见闻、新浪、金十，单源 Cookie 过期优雅降级并 Bark 提醒）与复用既有稳定行情源（`yfinance` / 腾讯 / 新浪 / `BaoStock`）。小红书保留高权重校准插件位（`.runtime/inbox/xhs/`），不强绑每日自动流程。
3. **三轨情绪指标与背离警示**：并列展示 ① 社交文本极性（0–100）、② 近 20 日声量 Z-Score、③ 客观盘面情绪锚，显式标出社交过热/恐慌与盘面背离警示。
4. **DeepSeek 谷值 5 折门禁与防烧钱机制**：采用采集与打分时间解耦（A 股 16:00 冻结采集 → 18:05 谷值打分；美股美东 17:30 采集并天然落在谷值窗口直接打分），强制代码级高峰拦截、每批 20–30 条 JSON 打包、每市场 Top 100 配额、内容哈希缓存与故障降级 `DEGRADED_LEXICON`。
5. **无域名交付与 Google Drive 归档**：VPS 定时输出自包含 HTML 日报 + 邮件推送 + Bark 极端/异常提醒 + 对外只读 `emotion_summary.json` 契约；历史快照、JSONL 账本与缓存增量同步至 Google Drive `EmotionIndex/`，Git 严守零数据入库。

## 2026-11-29 · V2.1 数据扩容、盘中多批次不可变采集与物理隔离回溯决策

### 背景
`2026-11-29` 实盘验收中发现，单日单次冻结采集、单页无翻页、弱势板块无关键词预路由与 Top-100 截断导致可用样本不足（防御红利板块 US 0 条 / CN 1 条，财联社仅 20 条，ApeWisdom 占 20% 权重却永远跳过），且超额帖子与历史冷启动阶段缺乏面向研究的分析出口。

### 决策（详见 [docs/PLAN_V2_1_DATA_EXPANSION.md](PLAN_V2_1_DATA_EXPANSION.md)）
1. **盘中多批次不可变冻结采集（PR-5）**：引入 `--append` 与 `--scope social|anchors|all`，按 `<platform>/<YYYY-MM-DD>/<HHMMSSZ>_<hex8>.json` 追加不可变批次（向后兼容 V1 单文件），跨 UTC 日扫描加载并按最早 `available_at` 去重，既大幅提升盘中覆盖率又进一步收紧点时真实性。
2. **免费公开源声明式配置、翻页扩容与权重修正（PR-6）**：引入无凭证 `configs/feeds.json` 与有界分页器，扩充 StockTwits 20 标的/原生多空标签、Bluesky 100×3 翻页、US 标准财经 RSS、Finnhub 免费新闻与 CN 公开 7x24 快讯（零 AKShare、零反爬破解）；将 ApeWisdom 移出文本极性权重改为独立 Reddit 热度审计信号，调整 US 自动权重为 `stocktwits 0.25 / us_news 0.25 / bluesky 0.20 / chinese_news 0.15 / xueqiu 0.15`，CN 为 `cls 0.30 / chinese_news 0.35 / xueqiu 0.25 / jisilu 0.10`。
3. **板块关键词预路由与默认 300 条双分层精选（PR-7）**：新增 `configs/sector_keywords.json` 纯内存预路由，DeepSeek 默认日配额由 100 提至 300（支持 `EMOTION_INDEX_DAILY_LIMIT` 覆盖），执行“同文指纹去重 + 4 板块保底 + 平台权重填满”双分层抽样；超额帖子留在声量与研究仓，不混入词典分污染轨①。
4. **只读研究宽表导出与物理隔离的历史回溯（PR-8）**：新增 `export` 输出全量 `POINT_IN_TIME_VERIFIED` 研究 SQLite/JSONL 宽表；新增 `backfill` 物理隔离在 `.runtime/data/research_backfill/` 并通过 SQLite `CHECK` 约束强制标记 `POST_HOC_UNVERIFIED`，严禁写入实盘 `raw/` 与 `ledger/`。

## 2026-11-30 · PR-8 研究数据来源与评分隔离

1. 点时导出使用已发布日报的观察窗口。同帖保留最早可见的快照，再校验 `window_start <= published_at <= available_at <= cutoff_at`。没有日报的 UTC 采集日使用当天的观测窗口。日报指标按原始成品导出，缓存按内容指纹和模型版本关联原文，另由 `was_llm_scored` 暴露缓存命中。
2. 回溯原始收据与分析库采用独立路径和事后标签，实盘加载器拒绝带事后标签的快照。回溯 DeepSeek 分数独立保存，仅在共用数据库登记计费日、市场和内容哈希等配额记录。
3. SQLite 和 JSONL 分别在同目录暂存完成后原子替换，按申请时间范围刷新。研究产物纳入 rclone 归档，回溯原始收据与回溯分数缓存保留在本机。
4. 同源同标的日线及同系列同时间的 GDELT 情绪值按主键去重。保留时间最新的响应，响应时间相同时保留最后一行。原始响应保留全部上游记录。

## 2026-12-02 · 延长双市场社交采集与周日晚间报告

1. 盘前与晚间追加免费社交采集。盘面锚按北京时间 16:00 和美东 17:30 冻结。交易日报在北京 22:30（CN）和 08:30（US）追加终批采集后生成。美股对应美东前一日 19:30 EST 或 20:30 EDT，保留北京时间高峰门禁前的 30 分钟。
2. 采集收据按开始时刻判定交易所当地日期，原始目录继续按 UTC 日期组织。无显式截止时刻时，探测范围限于当地自然日，出报继续使用默认 24 小时的点时窗口。
3. 周日晚间报告使用 `weekend` 会话和独立文件名。报告顶栏展示社交文本极性，休市期间跳过盘面锚。近 20 个交易日账本用于只读声量对照与趋势。研究导出新增 `daily_summary.session`，同日优先读 `close`，否则读取带点时来源标记的周末摘要。
4. DeepSeek 默认每日每市场上限从 300 提到 500，四个风格板块保底从 20 提到 35，继续按配置配额缩放。计划服务继续共用 `scheduled.lock` 并遵守谷值门禁。

## 2026-12-04 · 调整数据采集规则红线

- 根据项目方要求，从 [AGENTS.md](../AGENTS.md)、[docs/SPEC_V2.md](SPEC_V2.md) 与 [docs/PLAN_V2_1_DATA_EXPANSION.md](PLAN_V2_1_DATA_EXPANSION.md) 中移除“禁止反爬对抗代码”的文档红线。
- 其余核心工程约束保持不变：7 层单向无环架构、纯计算层禁 I/O、零 `akshare` 依赖、点时防泄漏契约（`published_at <= available_at <= cutoff_at`）、DeepSeek 谷值 5 折门禁与零运行产物/凭证入库。

## 2026-12-04 · 扩充双市场 RSSHub 讨论路由

- CN 新增淘股吧独立社区来源，默认采集总版和精华。雪球默认采集 CN 热帖、今日话题及双市场各六个核心标的的讨论（`/xueqiu/stock_info/:id/discuss`，VPS 实测稳定返回 200，避开易触发 503 的 `stock_comments` 路由）。集思录默认路径修正为 `/jisilu/explore`。
- CN 自动源权重调整为财联社 25%、中文快讯 25%、雪球 20%、淘股吧 20%、集思录 10%，媒体快讯与社区讨论各占一半。小红书有可用数据时占 40%。

## 2026-12-04 · 抖音开放 CLI 与核心情绪标的扩容

1. 双市场通过抖音开放 CLI 采集市场相关视频及高赞视频首屏评论，默认关闭。冻结保留 UTC 实际发布时间与采集时刻，剥离评论响应中的 HTTP 追踪头。日报和 Bark 从最近一次合规的对应来源采集收据读取登录失效状态。
2. US 自动权重依次为 StockTwits 25%、美股新闻 20%、Bluesky 20%、中文快讯 15%、雪球 10%、抖音 10%。CN 自动权重依次为财联社 20%、中文快讯 20%、雪球 20%、淘股吧 15%、抖音 15%、集思录 10%。小红书校准权重继续为 US 30%、CN 40%。
3. 扩充双市场核心情绪标的和主题词。关键词完整短语优先于其内部的通用词，独立出现的跨板块信号仍回落到宽基。配置见 [采集源](../configs/feeds.json)、[板块代码](../configs/sectors.json) 和 [板块关键词](../configs/sector_keywords.json)。
