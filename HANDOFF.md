# 跨设备恢复与当前状态（HANDOFF）

## 1. Current State (Single Source Of Truth)

- **项目名称**：`emotion-index`（社交媒体股市情绪监控与情绪指数系统）
- **本地工作目录**：各开发机上以各自克隆的单一仓库根目录 `emotion-index/` 为准（遵循 [AGENTS.md](AGENTS.md) 单一工作树约束）
- **远端仓库**：`https://github.com/EFSing/emotion-index.git`
- **默认主分支**：`main`
- **当前语义阶段** `EXTENDED_CAPTURE_AND_WEEKEND_REPORT_MERGED`。在已交付的 [V2.1 基线](docs/PLAN_V2_1_DATA_EXPANSION.md)上，[PR #1](https://github.com/EFSing/emotion-index/pull/1) 已将扩展采集与周日晚间报告合入 `main`（`02bc6cd`）。
- **部署模板**共 10 组，覆盖双市场盘前与晚间采集、盘面锚冻结、交易日报和周日晚间独立报告。盘面锚在北京时间 16:00 和美东 17:30 冻结。
- **动态 Git / GitHub 状态**：`EXTERNAL_VERIFY_REQUIRED`（每次会话启动时通过 `git status -sb`、`git log -n 5` 及 GitHub Actions 页面实时核验）
- **Next Action（新设备/公司电脑交接步骤）**：
  1. 拉取远端并核验最新 `origin/main` 和 [main CI](https://github.com/EFSing/emotion-index/actions/workflows/ci.yml?branch=main)。
  2. 从 `main` 安装和校验 10 组 VPS 定时单元，核对 `systemctl list-timers 'emotion-index-*'` 的下次触发时间。采用按需 RSSHub 的服务器为所有执行采集的服务配置 RSSHub 依赖。参见 [deploy/systemd/README.md](deploy/systemd/README.md)。

## 2. 合并基线与里程碑台账

恢复时核对 [main 提交记录](https://github.com/EFSing/emotion-index/commits/main/)、[main CI 状态](https://github.com/EFSing/emotion-index/actions/workflows/ci.yml?branch=main)、[当前状态](docs/CURRENT_STATUS.md) 与 [V2.1 数据扩容定稿计划](docs/PLAN_V2_1_DATA_EXPANSION.md)。

| 阶段 / PR | 分支 | 状态 | 说明 |
| --- | --- | --- | --- |
| V1 初始化基线 | `main` | 已建立 | 完成目录防乱治理、7 层单向模块化架构、`emotion-index smoke` 离线冒烟流水线、架构静态门禁测试与跨平台 CI |
| V2 PR-1 | `codex/pr-1-dual-market-emotion-index` | 已合并 `main` | 完成双市场权重与 4 大板块配置、核心不可变领域模型、时点筛选与板块路由、缺源/小红书重归一化聚合、20 日声量 Z-Score 与背离警示纯内存引擎及全离线单测 |
| V2 PR-2 | `codex/pr-2-data-providers` | 已合并 `main` | 完成免费公开源适配器（ApeWisdom/Bluesky/StockTwits/RSSHub/美股与 A 股盘面锚/小红书 Inbox）、原始响应原子冻结与 SHA-256 校验、`capture` 子命令及全仓库禁 `akshare` 与纯计算层禁系统时钟门禁 |
| V2 PR-3 | `codex/pr-3-deepseek-scoring` | 已合并 `main` | 完成 DeepSeek 谷值 5 折窗口门禁、SQLite 持久化哈希缓存与并发配额事务、中英双语词典降级（`DEGRADED_LEXICON`）、冻结快照帖子解析、按平台权重分层 Top-N 精选及 `score` 子命令 |
| V2 PR-4 | `codex/pr-4-report-ledger-deploy` | 已合并 `main` | 完成美股/A 股客观盘面情绪锚解析、JSONL 幂等历史账本、V2 三轨自包含中文 HTML 日报与只读 `emotion_summary` 原子两阶段发布、SMTP/Bark 通知、rclone Google Drive 增量同步与 60 天清理、及 VPS systemd 定时部署模板 |
| V2 实盘适配与 V2.1 规划 | `codex/deepseek-flash-deploy` | 已合入 `main` | 完成 `deepseek-flash` 切换、腾讯 `qfq` 兼容、Bluesky 公开多作者 Feed、Cboe VIX 回退、跨设备路径去硬编码，以及 V2.1 数据扩容定稿计划 [docs/PLAN_V2_1_DATA_EXPANSION.md](docs/PLAN_V2_1_DATA_EXPANSION.md) |
| V2.1 PR-5 | `feat/pr-5-intraday-multibatch-capture` | 已合并 `main` | 盘中多批次不可变采集、跨 UTC 日回放和双市场定时模板 |
| V2.1 PR-6 | `feat/pr-6-free-sources-and-pagination` | 已合并 `main`（`4949f45`） | 声明式源配置、有界分页、免费美股新闻与 A 股 7×24 快讯、StockTwits 原生多空标签、ApeWisdom 独立热度及双市场新权重 |
| V2.1 PR-7 | `feat/pr-7-sector-routing-and-stratified-quota` | 已合并 `main`（`929a179`） | 中英文关键词预路由、每市场默认 300 条可配配额、同平台同文共享打分缓存、风格板块保底及按有效平台权重精选 |
| V2.1 PR-8 | `feat/pr-8-research-export-and-isolated-backfill` | 已合入 `main`（`8ee1d61`） | 五张点时研究宽表、隔离回溯、独立评分缓存与共享 DeepSeek 配额、研究产物 Google Drive 归档。离线复验覆盖发布时间下界及日线和 GDELT 主键去重 |
| [扩展采集与周日晚间报告](https://github.com/EFSing/emotion-index/pull/1) | `feat/extended-capture-and-weekend-report` | 已合入 `main`（`02bc6cd`） | 双市场延后交易日报、周末独立报告、跨 UTC 日归属校验及 10 组 VPS 定时模板 |

## 3. 新设备 / 新会话最小恢复路径

```powershell
cd <path-to>\emotion-index
git status --short --branch
# 标准 venv（或使用 uv: uv venv .venv --python 3.12 && uv pip install --python .\.venv\Scripts\python.exe -e .）
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-cache-dir -e .
$env:PYTHONDONTWRITEBYTECODE = '1'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\emotion-index.exe smoke
```
