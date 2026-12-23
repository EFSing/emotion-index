# Emotion Index VPS 定时部署

| 服务 | 调度 | 工作 |
| --- | --- | --- |
| `emotion-index-cn-intraday` | 周一至周五 08:15、09:30、11:35、13:30、15:05、18:30、20:30，`Asia/Shanghai` | 追加冻结 A 股盘前、盘中和晚间社交与快讯批次 |
| `emotion-index-cn-capture` | 周一至周五 16:00，`Asia/Shanghai` | 追加冻结 A 股社交与盘面锚批次 |
| `emotion-index-cn-report` | 周一至周五 22:30，`Asia/Shanghai` | 追加终批社交采集，在谷值窗口打分并交付交易日报 |
| `emotion-index-cn-weekend-capture` | 周日 12:00、16:00、19:30，`Asia/Shanghai` | 追加冻结 A 股周日社交批次 |
| `emotion-index-cn-weekend-report` | 周日 22:30，`Asia/Shanghai` | 追加终批社交采集并交付周日晚间报告 |
| `emotion-index-us-intraday` | 周一至周五 07:00、09:30、12:30、15:30、18:45、22:30，`America/New_York` | 追加冻结美股盘前、盘中和晚间社交与快讯批次 |
| `emotion-index-us-capture` | 周一至周五 17:30，`America/New_York` | 追加冻结美股社交与盘面锚批次 |
| `emotion-index-us-daily` | 周二至周六 08:30，`Asia/Shanghai` | 追加终批社交采集，打分并交付美东前一交易日的报告 |
| `emotion-index-us-weekend-capture` | 周日 12:00、16:00、18:45，`America/New_York` | 追加冻结美股周日社交批次 |
| `emotion-index-us-weekend-report` | 周一 08:30，`Asia/Shanghai` | 追加终批社交采集并交付美东周日晚间报告 |

`--current-session` 按交易所本地日期选择会话。`close` 只处理工作日并遵循各市场休市配置，`weekend` 只处理交易所当地周日。北京时间 08:30 对应 UTC 00:30 和美东前一日 19:30 EST 或 20:30 EDT，距离北京时间 09:00 高峰门禁还有 30 分钟。每次 DeepSeek 请求仍由谷值门禁检查。机器错过计划时刻时，定时器跳过补触发。

出报默认以该会话最后一轮有效采集收据的完成时间为 `cutoff_at`，回放最近 24 小时。没有收据时，从交易所本地日期覆盖的 UTC 批次探测最近的已冻结观测。需要严格按 A 股 16:00 回放时，可传入 `--capture-date YYYY-MM-DD --cutoff-at YYYY-MM-DDT16:00:00+08:00`，晚于截止时间的样本会被排除。每个日期与会话各冻结一份报告。

手工运行 `emotion-index capture --market CN --append --scope social` 可追加盘中批次，`--scope anchors` 只采盘面锚。默认命令继续生成单日快照，日报兼容读取两种格式。批次按 UTC 日期归档到 `raw/<市场>/<平台>/<日期>/<HHMMSSZ>_<hex8>.json`。回放跨 UTC 零点读取，并保留同帖最早可见的内容和互动数据。

## 安装

在 VPS 上将唯一 checkout 放在 `/opt/emotion-index`，用 Python 3.12 或更新版本建立项目内 `.venv` 并执行 `.venv/bin/pip install -e .`。创建专用系统用户及同名组 `emotion-index`，让该用户可以读取代码和虚拟环境，并拥有 `.runtime/` 的写入权限。安装 systemd、时区数据库、rclone 和 util-linux 的 flock。使用其他部署路径或用户时，修改服务模板中的对应值。

将环境文件放在未入库的 `/etc/emotion-index/emotion-index.env`，所有者设为 root，权限设为 `0600`。systemd 读取该文件并注入服务进程。变量按需填写。

| 环境变量 | 用途 |
| --- | --- |
| `DEEPSEEK_API_KEY`、`EMOTION_INDEX_DEEPSEEK_HOLIDAYS` | DeepSeek 凭证及可选的额外中国法定节假日（逗号分隔 ISO 日期，与内置年度节假日表取并集；内置已含 2027 年 18 个工作日，留空自动生效） |
| `EMOTION_INDEX_DAILY_LIMIT` | 可选，覆盖每个北京时间计费日、每市场默认 500 条的 DeepSeek 配额。默认配额下四个风格板块各预留 35 条 |
| `EMOTION_INDEX_CN_MARKET_HOLIDAYS`、`EMOTION_INDEX_US_MARKET_HOLIDAYS` | 可选，在内置年度休市表基础上追加的额外休市日（逗号分隔 ISO 日期，与内置表取并集；内置已含 2027 年 CN 18 个工作日 / US 10 个全天休市日，留空自动生效） |
| `EMOTION_INDEX_RSSHUB_BASE_URL` | 可选的自托管 RSSHub 基址，启用 `configs/feeds.json` 中的各市场默认路由 |
| `EMOTION_INDEX_RSS_<US或CN>_<来源>_URL`、对应的 `_COOKIE` | 显式 RSS/RSSHub 地址及可选认证。URL 用逗号或换行分隔，可覆盖对应的默认路由。来源键包括 `XUEQIU`、`XUEQIU_USER`、`CLS`、`WALLSTREETCN`、`JIN10`，以及 CN 的 `SINA`、`GELONGHUI`、`TAOGUBA`、`JISILU` |
| `EMOTION_INDEX_FINNHUB_TOKEN` | 可选，启用 Finnhub 免费市场与公司新闻 |
| `EMOTION_INDEX_FINNHUB_SENTIMENT_ENABLED` | 可选，具有接口权限时设为 `1` 请求 `news-sentiment` |
| `EMOTION_INDEX_DOUYIN_ENABLED` | 可选，设为 `1` 启用双市场抖音视频搜索与热门视频的评论采集 |
| `EMOTION_INDEX_DOUYIN_BIN` | 可选的 CLI 可执行文件路径。省略时依次查找 PATH 和当前用户的默认安装目录 |
| `EMOTION_INDEX_DOUYIN_TIMEOUT` | 每次 CLI 调用的超时秒数，默认 `30.0` |
| `EMOTION_INDEX_CNN_FEAR_GREED_URL` | 可选的获授权 CNN 恐慌与贪婪指数 JSON 地址。返回 `fear_and_greed.score` 和带时区的 `fear_and_greed.timestamp`。留空时不发起请求 |
| `EMOTION_INDEX_SMTP_HOST`、`EMOTION_INDEX_SMTP_FROM`、`EMOTION_INDEX_SMTP_TO` | SMTP 主机、发件邮箱、逗号分隔的收件邮箱。留空 HOST 可关闭邮件 |
| `EMOTION_INDEX_SMTP_TLS`、`EMOTION_INDEX_SMTP_PORT`、`EMOTION_INDEX_SMTP_USER`、`EMOTION_INDEX_SMTP_PASSWORD` | 默认 `starttls` / 587，支持 `ssl` / 465。启用认证时同时设置用户名和密码 |
| `EMOTION_INDEX_BARK_KEY`、`EMOTION_INDEX_BARK_URL` | Bark 设备密钥及可选 HTTPS 服务地址，默认 `https://api.day.app`。留空设备密钥可关闭 Bark |
| `EMOTION_INDEX_RCLONE_REMOTE` | rclone 远端名，默认 `gdrive` |
| `RCLONE_CONFIG` | rclone 配置文件路径。Google Drive 使用 OAuth 时设为 `/var/lib/emotion-index/rclone/rclone.conf`，供服务读取并回写刷新的 Token |
| `EMOTION_INDEX_RCLONE_LOCK_FILE` | 可选，共享 rclone 独占锁路径。默认使用 `RCLONE_CONFIG` 同目录下的 `rclone.lock`。未设置配置文件时使用 `.runtime/tmp/rclone.lock` |
| `EMOTION_INDEX_PAGES_REMOTE_URL` | Pages 仓库 SSH 或 HTTPS 地址。留空时，定时报告只生成本地看板 |
| `EMOTION_INDEX_PAGES_BRANCH` | Pages 发布分支，默认 `gh-pages` |
| `EMOTION_INDEX_PAGES_SSH_COMMAND` | 可选，给 Pages 推送指定 SSH 命令，例如使用专用 deploy key。服务账号须能读取密钥并校验远端主机 |

Google Drive 使用 OAuth 时，把已授权的 `rclone.conf` 安装到专用状态目录。rclone 会在同一目录创建临时文件，再原子替换配置，因此服务账号需要目录写入权限。`/etc/emotion-index/` 继续由 root 管理。

```sh
sudo install -d -o root -g emotion-index -m 0750 /var/lib/emotion-index
sudo install -d -o emotion-index -g emotion-index -m 0700 /var/lib/emotion-index/rclone
sudo install -o emotion-index -g emotion-index -m 0600 /path/to/authorized/rclone.conf /var/lib/emotion-index/rclone/rclone.conf
```

在环境文件设置 `RCLONE_CONFIG=/var/lib/emotion-index/rclone/rclone.conf`。从 `RCLONE_CONFIG_GDRIVE_TOKEN` 迁移时，配置好文件后移除该环境变量，使 rclone 从文件读取并持久化 OAuth Token。迁移已有 VPS 时，在计划任务空闲时执行，并使用同一把 `scheduled.lock` 防止同步期间更换配置。若 `market-fragility-cn` 也使用该配置文件，两个项目默认使用同一把 `/var/lib/emotion-index/rclone/rclone.lock`。若覆盖锁路径，请将 `EMOTION_INDEX_RCLONE_LOCK_FILE` 与 `MFCN_RCLONE_LOCK_FILE` 设为同一路径，并确保两个服务账号都有相应的写权限。

升级已有 VPS 时，先停止待更新的现有 `.timer`，并等待已经启动的采集或出报服务结束。对运行中的定时器更改 `OnCalendar` 并直接重载时，systemd 可能立即触发新日历中已经过去的时刻，即使配置了 `Persistent=false`。

从仓库根目录执行以下安装命令。使用按需 RSSHub 的 VPS 在 `daemon-reload` 前，需为新增采集服务和现在包含采集步骤的 `emotion-index-cn-report.service` 沿用现有 RSSHub 的 `Wants=` 与 `After=` drop-in。

```sh
sudo install -d -o emotion-index -g emotion-index -m 0700 /opt/emotion-index/.runtime/tmp
sudo install -m 0644 deploy/systemd/*.service deploy/systemd/*.timer /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/emotion-index-*.service /etc/systemd/system/emotion-index-*.timer
sudo systemctl daemon-reload
sudo systemctl enable --now emotion-index-cn-intraday.timer emotion-index-cn-capture.timer emotion-index-cn-report.timer \
  emotion-index-cn-weekend-capture.timer emotion-index-cn-weekend-report.timer \
  emotion-index-us-intraday.timer emotion-index-us-capture.timer emotion-index-us-daily.timer \
  emotion-index-us-weekend-capture.timer emotion-index-us-weekend-report.timer
systemctl list-timers 'emotion-index-*'
```

查看运行日志可用 `journalctl -u emotion-index-cn-report -u emotion-index-us-daily`。当前会话采集缺失时，计划出报会报错并保留已有报告。手工补报使用 `emotion-index report --market CN --capture-date YYYY-MM-DD`，补报周日时加 `--session weekend`。对接交付前，可带上 `--sync --dry-run` 查看归档计划。该模式仍生成本地报告，并跳过通知、远端写入和本地清理。

如果 VPS 将 RSSHub 部署为 `StopWhenUnneeded=yes` 的按需服务，最后一个采集任务结束后，RSSHub 应回到 `inactive (dead)` 且 `Result=success`。当前 VPS 通过 `30-graceful-stop.conf` 让容器内的 Node 直接接收 `SIGTERM`，由 `/usr/local/libexec/emotion-index-rsshub-entrypoint.mjs` 关闭 HTTP 服务后退出。升级固定镜像时，复验 `/healthz`、实际 RSS 路由和容器退出码 `0`。

## 双市场看板

四个出报服务都启用 `report --publish-site`。每次出报后更新 `.runtime/artifacts/site/index.html` 和同目录的 `dashboard-summary.json`。两个文件只含公开汇总指标。配置远端后，服务用当次看板的单个根提交覆盖 Pages 分支。请使用专用发布分支，并在 GitHub Pages 中选择从该分支根目录部署。推送失败时，日报仍执行已请求的通知和归档，随后报告交付错误。

部署前可用 `emotion-index publish-site --dry-run` 生成本地产物并验证孤立根提交。需手工发布时运行 `emotion-index publish-site --push`。

停发邮件时，将 `EMOTION_INDEX_SMTP_HOST` 留空并保留服务命令里的 `--notify`。继续配置 `EMOTION_INDEX_BARK_KEY` 即可保留 Bark 告警。

## 日报契约与归档

- 本地 HTML 为 `.runtime/artifacts/daily/EMOTION_<market>_<YYYY-MM-DD>_close.html`。下游以同目录 `emotion_summary_<market>_<YYYY-MM-DD>.json` 的出现作为发布完成标记。HTML 和账本先落盘，JSON 最后原子发布。中断后用同样的命令可恢复至同一份冻结结果。重试通知可能重复投递。
- 周日晚间报告单独发布 `EMOTION_<market>_<YYYY-MM-DD>_weekend.html` 和 `emotion_summary_<market>_<YYYY-MM-DD>_weekend.json`，其中日期为交易所当地周日。报告展示社交文本极性和按最近 20 个交易日计算的声量对照。周末仅采集社交源，历史账本用于只读回放。
- JSON `schema_version=2`。大盘三轨和 `composite_score` 位于顶层，`sectors` 以四个板块枚举为键。缺失数值为 `null`。声量使用截止时可见的可用帖子数，历史读取排除本日和晚于截止的记录。无可用文本来源的日报保留趋势记录，但该日不进入声量基线。HTML 内的 `emotion-index-audit` JSON 与同日摘要相同。
- Bluesky 每轮通过 AppView 读取 Stock Market、Trading 和 BlueStocks 三条面向多作者的公开讨论流。筛选与美股相关的原创帖，按帖子去重，并用 `configs/sectors.json` 的标的归属分配板块。该样本受各讨论流的选帖规则影响。
- 设置 `EMOTION_INDEX_RSSHUB_BASE_URL` 后，CN 默认采集雪球热帖、今日话题和核心标的讨论，以及淘股吧总版、精华和集思录广场 `/jisilu/explore`。US 默认采集雪球核心标的讨论。淘股吧每条路由的请求超时为 30 秒。缺源时按可用来源重算权重。
- 启用抖音前，在本地采集机或 Linux amd64 VPS 上用运行采集的同一系统账户执行 `douyin-open-cli auth login` 并扫码。systemd 模板的账户为 `emotion-index`。PC 设备 SDK 暂不支持 Linux arm64 的扫码授权。关闭抖音或登录失效且没有可用抖音样本时，日报按可用来源重算权重。登录失效会在日报标记，并在已配置 Bark 时发送提醒。
- 盘面锚按可用分量等权。宽基与风格方向以 50 为中性，每 1 个百分点对应 10 分，单项约束在 0–100。A 股有足够量能历史时，将涨跌幅乘以当日量与之前 20 个交易日均量之比，倍率限定为 0.5–1.5。美股 VIX 以 20 为中性，每高 1 点扣 2 分，五日每上涨 1% 再扣 1 分。若 Yahoo 没有截止时可见的当日 VIX，使用同期冻结的 Cboe 当日收盘值。风格锚综合自身涨跌与相对宽基表现，防御风格跑赢在大盘部分表示偏避险。未到截止时刻可见、陈旧或不可用的报价不会进入计算。
- SMTP 发送中文摘要和完整 HTML 附件。Bark 在极度狂热、极度恐慌、词典降级或雪球认证失败时触发。
- rclone 增量归档到 `<remote>:EmotionIndex/` 下的 `raw/`、`ledger/`、`artifacts/daily/`、`artifacts/research/`、`cache/`。研究目录和缓存的 SQLite sidecar 文件（`-journal`、`-wal`、`-shm`）均排除。成功后才清理本地约定路径中超过 60 个 UTC 日的原始快照与收据，远端保留历史。计划服务共用 `flock` 锁，手工修改或备份运行数据时也使用该锁。恢复时分别把目录复制回 `.runtime/data/raw/`、`.runtime/data/ledger/`、`.runtime/artifacts/daily/`、`.runtime/artifacts/research/`、`.runtime/cache/`。

## 研究数据运维

按需从项目根目录运行 `emotion-index export --market US --format both`，可用 `--start` 和 `--end` 限制导出日期。有报告时按报告标注的交易所本地日期与观察窗口导出，其余日期采用 UTC 采集日。研究表 `daily_summary.session` 标识 `close` 或 `weekend`，同一天优先使用 `close`。下一次成功的 rclone 归档会同步已发布的研究 SQLite 和 JSONL。

`emotion-index backfill` 由研究人员手动运行，默认用词典打分。回溯分析结果随 `artifacts/research/` 归档，原始响应和回溯打分缓存留在本机 `.runtime/data/research_backfill/`。恢复时将 `backfill_*` 分析文件放回 `artifacts/research/<market>/`，保留 `POST_HOC_UNVERIFIED` 标签。
