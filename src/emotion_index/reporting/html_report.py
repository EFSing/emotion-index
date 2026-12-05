"""Self-contained HTML report generator for Emotion Index snapshots."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import html
import json

from emotion_index.domain.ledger import LedgerEntry
from emotion_index.domain.market import MarketSnapshot, ThreeTrackReading
from emotion_index.domain.models import ResearchReportProjection


def render_html_report(projection: ResearchReportProjection) -> str:
    snap = projection.snapshot
    win = snap.window

    audit_payload = {
        "snapshot_id": win.snapshot_id,
        "market": win.market,
        "trading_date": win.trading_date,
        "session": win.session,
        "window_start": win.window_start.isoformat(),
        "cutoff_at": win.cutoff_at.isoformat(),
        "model_version": snap.model_version,
        "eligible_post_count": snap.eligible_post_count,
        "late_unavailable_count": snap.late_unavailable_count,
        "out_of_window_count": snap.out_of_window_count,
        "net_sentiment": snap.net_sentiment,
        "emotion_index": snap.emotion_index,
        "regime": snap.regime.value,
        "tickers": [
            {
                "ticker": t.ticker,
                "mention_count": t.mention_count,
                "net_sentiment": t.net_sentiment,
                "emotion_index": t.emotion_index,
            }
            for t in projection.ticker_summaries
        ],
    }
    audit_json = html.escape(json.dumps(audit_payload, ensure_ascii=False, indent=2))

    ticker_rows = "".join(
        f"<tr><td>{html.escape(t.ticker)}</td><td>{t.mention_count}</td>"
        f"<td>{t.net_sentiment:+.4f}</td><td>{t.emotion_index:.2f}</td></tr>"
        for t in projection.ticker_summaries
    )
    platform_rows = "".join(
        f"<tr><td>{html.escape(p.platform)}</td><td>{p.post_count}</td>"
        f"<td>{p.net_sentiment:+.4f}</td><td>{p.emotion_index:.2f}</td></tr>"
        for p in projection.platform_summaries
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>Emotion Index Report · {html.escape(win.market)} {html.escape(win.trading_date)}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; margin: 2rem auto; max-width: 920px; color: #1f2937; }}
    .card {{ border: 1px solid #e5e7eb; border-radius: 8px; padding: 1.25rem; margin-bottom: 1.25rem; background: #fff; }}
    .index-val {{ font-size: 2.2rem; font-weight: 700; color: #111827; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 0.75rem; }}
    th, td {{ text-align: left; padding: 0.5rem 0.75rem; border-bottom: 1px solid #e5e7eb; }}
    th {{ background: #f9fafb; }}
    pre {{ background: #f3f4f6; padding: 0.75rem; border-radius: 6px; overflow-x: auto; font-size: 0.85rem; }}
  </style>
</head>
<body>
  <h1>社交媒体股市情绪指数报告（Emotion Index）</h1>
  <div class="card">
    <div><strong>快照身份：</strong>{html.escape(win.snapshot_id)}（市场：{html.escape(win.market)} · 交易日：{html.escape(win.trading_date)} · 时段：{html.escape(win.session)}）</div>
    <div><strong>观察窗口：</strong>{html.escape(win.window_start.isoformat())} 至 {html.escape(win.cutoff_at.isoformat())}</div>
    <p class="index-val">{snap.emotion_index:.2f} / 100 · {html.escape(snap.regime.value)}</p>
    <div>净情绪极性：{snap.net_sentiment:+.4f} ｜ 有效入池帖子：{snap.eligible_post_count} ｜ 晚于截止剔除（防未来泄漏）：{snap.late_unavailable_count} ｜ 窗口外剔除：{snap.out_of_window_count}</div>
  </div>
  <div class="card">
    <h2>按标的（Ticker）情绪分布</h2>
    <table>
      <thead><tr><th>标的</th><th>提及帖数</th><th>净情绪</th><th>情绪指数</th></tr></thead>
      <tbody>{ticker_rows}</tbody>
    </table>
  </div>
  <div class="card">
    <h2>按来源平台情绪分布</h2>
    <table>
      <thead><tr><th>平台</th><th>有效帖数</th><th>净情绪</th><th>情绪指数</th></tr></thead>
      <tbody>{platform_rows}</tbody>
    </table>
  </div>
  <div class="card">
    <h2>内嵌审计收据（JSON）</h2>
    <pre id="emotion-index-audit">{audit_json}</pre>
  </div>
</body>
</html>
"""

SECTOR_NAMES = {
    "TECH_GROWTH": "科技成长",
    "CYCLICAL_FINANCE": "顺周期与金融",
    "DEFENSIVE_DIVIDEND": "防御红利",
    "HIGH_BETA_THEME": "高弹性题材与小盘",
}
SECTOR_ORDER = (
    "TECH_GROWTH",
    "CYCLICAL_FINANCE",
    "DEFENSIVE_DIVIDEND",
    "HIGH_BETA_THEME",
)
SECTOR_META: dict[str, dict[str, dict[str, str]]] = {
    "CN": {
        "TECH_GROWTH": {
            "scope": "光模块、存储芯片、国产 AI 算力与科创成长",
            "anchor": "创业板指 + 科创50",
            "tickers": "科创50 ETF / 中际旭创 / 兆易创新 / 寒武纪",
        },
        "CYCLICAL_FINANCE": {
            "scope": "银行、券商、保险、有色资源与工业周期",
            "anchor": "银行 ETF",
            "tickers": "银行 ETF / 证券 ETF / 东方财富 / 紫金矿业",
        },
        "DEFENSIVE_DIVIDEND": {
            "scope": "高股息红利、水电、煤炭、油气与运营商",
            "anchor": "红利 ETF",
            "tickers": "红利 ETF / 长江电力 / 中国神华 / 中国移动",
        },
        "HIGH_BETA_THEME": {
            "scope": "中证2000 小微盘、连板、游资与热门题材",
            "anchor": "中证2000 ETF",
            "tickers": "中证2000 / 中证2000 ETF / 同花顺",
        },
    },
    "US": {
        "TECH_GROWTH": {
            "scope": "AI 算力、光模块、存储芯片与大型科技成长股",
            "anchor": "纳指100 ETF",
            "tickers": "半导体 ETF / 英伟达 / 博通 / 美光 / 高意",
        },
        "CYCLICAL_FINANCE": {
            "scope": "银行、券商、工业周期、能源与有色资源",
            "anchor": "金融板块 ETF",
            "tickers": "金融板块 ETF / 工业板块 ETF / 摩根大通 / 埃克森美孚 / 自由港",
        },
        "DEFENSIVE_DIVIDEND": {
            "scope": "公用事业、必需消费、高股息、医疗与美债",
            "anchor": "公用事业 ETF",
            "tickers": "公用事业 ETF / 红利 ETF / 20年+美债 ETF / 医疗保健 ETF / 宝洁",
        },
        "HIGH_BETA_THEME": {
            "scope": "罗素2000 小盘、加密资产代理股与高贝塔题材",
            "anchor": "罗素2000 ETF",
            "tickers": "罗素2000 ETF / ARK创新 ETF / 特斯拉 / Palantir / MicroStrategy",
        },
    },
}
BROAD_ANCHOR_DESC = {
    "CN": "上证指数 + 沪深300 量比加权涨跌，叠加四大风格相对强弱",
    "US": "标普500 ETF + CNN 恐慌贪婪指数 + VIX 恐慌指数水平及 5 日变动 + 四大风格相对强弱",
}
ANCHOR_SYMBOL_NAMES: dict[str, dict[str, str]] = {
    "CN": {
        "sh000001": "上证指数",
        "sh000300": "沪深300",
        "sz399006": "创业板指",
        "sh000688": "科创50",
        "sh512800": "银行 ETF",
        "sh510880": "红利 ETF",
        "sh563300": "中证2000 ETF",
    },
    "US": {
        "cnn_fear_and_greed": "CNN 恐慌贪婪指数",
        "SPY": "标普500 ETF",
        "QQQ": "纳指100 ETF",
        "XLF": "金融板块 ETF",
        "XLU": "公用事业 ETF",
        "IWM": "罗素2000 ETF",
        "^VIX": "VIX 恐慌指数",
    },
}
US_TICKER_NAMES: dict[str, str] = {
    "SPY": "标普500 ETF",
    "QQQ": "纳指100 ETF",
    "DIA": "道琼斯工业平均指数 ETF",
    "XLK": "科技板块 ETF",
    "SMH": "半导体 ETF",
    "SOXX": "安硕半导体 ETF",
    "NVDA": "英伟达",
    "AAPL": "苹果",
    "MSFT": "微软",
    "AVGO": "博通",
    "AMD": "超威半导体",
    "TSM": "台积电",
    "MU": "美光",
    "WDC": "西部数据",
    "STX": "希捷",
    "SNDK": "闪迪",
    "COHR": "高意",
    "LITE": "鲁门特姆",
    "ALAB": "阿斯特拉实验室",
    "CRDO": "Credo 科技",
    "ANET": "Arista 网络",
    "GOOGL": "谷歌母公司 A 类股",
    "GOOG": "谷歌母公司 C 类股",
    "META": "脸书母公司",
    "AMZN": "亚马逊",
    "NFLX": "奈飞",
    "XLF": "金融板块 ETF",
    "XLI": "工业板块 ETF",
    "XLE": "能源板块 ETF",
    "JPM": "摩根大通",
    "GS": "高盛",
    "BAC": "美国银行",
    "XOM": "埃克森美孚",
    "CVX": "雪佛龙",
    "CAT": "卡特彼勒",
    "FCX": "自由港",
    "XLU": "公用事业 ETF",
    "XLP": "必需消费 ETF",
    "SCHD": "红利 ETF",
    "TLT": "20年+美债 ETF",
    "XLV": "医疗保健 ETF",
    "PG": "宝洁",
    "NEE": "新纪元能源",
    "KO": "可口可乐",
    "JNJ": "强生",
    "BRK.B": "伯克希尔·哈撒韦 B 类股",
    "IWM": "罗素2000 ETF",
    "ARKK": "ARK创新 ETF",
    "TSLA": "特斯拉",
    "PLTR": "帕兰提尔",
    "MSTR": "微策略",
    "COIN": "Coinbase 交易所",
    "HOOD": "罗宾汉证券",
    "SOXL": "三倍做多半导体 ETF",
    "RKLB": "火箭实验室",
    "SMCI": "超微电脑",
}
PLATFORM_META: dict[str, tuple[str, str]] = {
    "chinese_news": ("中文财经快讯", "华尔街见闻 / 新浪 / 东财 7×24"),
    "cls": ("财联社电报", "A 股盘中与收盘核心催化"),
    "xueqiu": ("雪球热议", "活跃个人投资者与核心标的讨论"),
    "douyin": ("抖音搜索", "短视频文案与评论区散户情绪"),
    "taoguba": ("淘股吧社区", "A 股短线与题材散户讨论"),
    "jisilu": ("集思录社区", "低风险与套利资金风向"),
    "xhs": ("小红书", "可选极端情绪人工校准源"),
    "stocktwits": ("StockTwits", "美股社区与原生多空标签"),
    "us_news": ("美股财经新闻", "海外主流财经 RSS / Finnhub"),
    "bluesky": ("Bluesky", "海外公开美股多作者讨论流"),
}
SOURCE_STATUS_LABELS = {
    "VERIFIED": ("已校验", "ok"),
    "SNAPSHOT_MISSING": ("未提供", "muted"),
    "SNAPSHOT_AFTER_CUTOFF": ("晚于截止", "warn"),
    "SNAPSHOT_INVALID": ("快照异常", "danger"),
}
FLAG_NAMES = {
    "DEGRADED_LEXICON": "部分或全部帖子回退至双语词典打分",
    "XHS_NOT_PROVIDED": "本日未导入小红书可选校准样本（已按自动公开源重算权重）",
    "XHS_NOT_SCORED": "已导入小红书样本，但本日未参与打分",
    "XUEQIU_COOKIE_EXPIRED_OR_UNAUTHORIZED": "雪球 Cookie 过期或未授权，本日已跳过雪球并自动重归一化权重",
    "DOUYIN_AUTH_REQUIRED": "抖音 CLI 登录凭据过期或缺失，本日已跳过抖音并自动重归一化权重",
    "SOCIAL_OVERHEATED_VS_MARKET_WEAK": "社交情绪过热但盘面偏弱（留意预期透支 / 诱多风险）",
    "SOCIAL_PANIC_VS_MARKET_RESILIENT": "社交情绪恐慌但盘面仍有韧性（留意情绪冰点 / 反向信号）",
    "EXTREME_EUPHORIA_WARNING": "社交情绪进入极度狂热区间（≥ 80）",
    "EXTREME_CAPITULATION_ALERT": "社交情绪进入极度恐慌区间（≤ 20）",
    "WARMUP": "历史样本不足 5 日（冷启动预热期）",
    "ZERO_VARIANCE": "历史声量无波动方差",
    "VOLUME_SPIKE": "讨论声量显著放大（Z ≥ +1.5）",
    "VOLUME_COLD": "讨论声量明显冷清（Z ≤ -1.0）",
    "NO_SOURCE_DATA": "缺少可用的声量观测",
}
INFO_FLAGS = frozenset({"XHS_NOT_PROVIDED", "XHS_NOT_SCORED", "WARMUP"})
DANGER_FLAGS = frozenset({
    "EXTREME_EUPHORIA_WARNING",
    "EXTREME_CAPITULATION_ALERT",
    "SOCIAL_OVERHEATED_VS_MARKET_WEAK",
    "DEGRADED_LEXICON",
    "XUEQIU_COOKIE_EXPIRED_OR_UNAUTHORIZED",
    "DOUYIN_AUTH_REQUIRED",
})
BEIJING_TZ = timezone(timedelta(hours=8))


def _number(value: float | None, *, signed: bool = False) -> str:
    if value is None:
        return "—"
    return f"{value:+.2f}" if signed else f"{value:.2f}"


def _int_fmt(value: int | None) -> str:
    if value is None:
        return "—"
    return f"{value:,}"


def _pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.1f}%"


def _flag(code: str) -> str:
    return f'{html.escape(FLAG_NAMES.get(code, code))} <code class="code-tag">{html.escape(code)}</code>'


def _score_band(score: float | None) -> tuple[str, str]:
    """Return (label, tone_class) for a 0–100 sentiment score."""
    if score is None:
        return ("暂无数据", "tone-none")
    if score >= 80.0:
        return ("极度乐观", "tone-hot")
    if score >= 60.0:
        return ("偏乐观", "tone-warm")
    if score >= 40.0:
        return ("中性", "tone-neutral")
    if score >= 20.0:
        return ("偏恐慌", "tone-cool")
    return ("极度恐慌", "tone-cold")


def _anchor_hint(score: float | None) -> str:
    if score is None:
        return "无行情锚"
    if score >= 85.0:
        return "放量领涨"
    if score >= 65.0:
        return "明显走强"
    if score >= 45.0:
        return "走势平稳"
    if score >= 25.0:
        return "相对跑输"
    return "显著承压"


def _bar_color(score: float | None) -> str:
    if score is None:
        return "#94a3b8"
    if score >= 80.0:
        return "#dc2626"
    if score >= 60.0:
        return "#ea580c"
    if score >= 40.0:
        return "#0f766e"
    if score >= 20.0:
        return "#0284c7"
    return "#1d4ed8"


def _parse_iso(stamp: str) -> datetime | None:
    try:
        cleaned = stamp[:-1] + "+00:00" if stamp.endswith("Z") else stamp
        parsed = datetime.fromisoformat(cleaned)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def _format_window(start_iso: str, end_iso: str) -> str:
    start_utc = _parse_iso(start_iso)
    end_utc = _parse_iso(end_iso)
    if start_utc is None or end_utc is None:
        return f"UTC {html.escape(start_iso)} 至 {html.escape(end_iso)}"
    start_bj = start_utc.astimezone(BEIJING_TZ)
    end_bj = end_utc.astimezone(BEIJING_TZ)
    return (
        f'北京时间 {start_bj.strftime("%Y-%m-%d %H:%M")} ～ {end_bj.strftime("%Y-%m-%d %H:%M")}'
        f'（UTC 截止 {end_utc.strftime("%m-%d %H:%M")}）'
    )


def _score_bar_html(score: float | None, *, compact: bool = False) -> str:
    pct = 0.0 if score is None else min(100.0, max(0.0, score))
    color = _bar_color(score)
    cls = "meter meter-sm" if compact else "meter"
    fill = (f'<span class="meter-fill" style="width:{pct:.1f}%;background:{color}"></span>'
            if score is not None else "")
    return f'<div class="{cls}" aria-hidden="true">{fill}<span class="meter-mid"></span></div>'


def _build_takeaways(summary: dict, market_code: str) -> list[str]:
    notes: list[str] = []
    weekend = summary.get("session") == "weekend"
    comp = summary.get("composite_score")
    text_s = summary.get("text_emotion_index")
    anchor = summary.get("market_anchor")
    anchor_s = anchor["anchor_score"] if isinstance(anchor, dict) else None

    if weekend:
        if text_s is not None:
            band_label, _ = _score_band(text_s)
            notes.append(f"大盘总览：周末休市，无盘面锚。社交文本极性为 <b>{text_s:.2f}</b>（{band_label}）。")
        else:
            notes.append("大盘总览：周末休市，无盘面锚。社交文本极性缺少可用数据。")
    elif comp is not None:
        band_label, _ = _score_band(comp)
        if text_s is not None and anchor_s is not None:
            gap = anchor_s - text_s
            if gap >= 10.0:
                relation = (
                    f"客观盘面锚（{anchor_s:.2f}）高于社交文本极性（{text_s:.2f}）"
                    f" {gap:.1f} 分，呈现「盘面走强、舆情仍克制」格局，暂未见散户盲目追高。"
                )
            elif gap <= -10.0:
                relation = (
                    f"社交文本极性（{text_s:.2f}）高于客观盘面锚（{anchor_s:.2f}）"
                    f" {abs(gap):.1f} 分，呈现「舆情暖于盘面」格局，需留意预期先行与回落风险。"
                )
            else:
                relation = (
                    f"社交文本极性（{text_s:.2f}）与客观盘面锚（{anchor_s:.2f}）基本共振，"
                    "市场主观预期与实际资金方向一致。"
                )
            notes.append(f"大盘总览：合成总分 <b>{comp:.2f}</b>（{band_label}）。{relation}")
        else:
            notes.append(f"大盘总览：合成总分 <b>{comp:.2f}</b>（{band_label}）。")
    elif text_s is not None:
        band_label, _ = _score_band(text_s)
        notes.append(f"大盘总览：本日缺少有效盘面锚，社交文本极性为 <b>{text_s:.2f}</b>（{band_label}）。")
    else:
        notes.append("大盘总览：本日有效样本不足，暂未生成大盘合成总分。")

    sectors = summary.get("sectors") or {}
    scored_sectors = [
        (SECTOR_NAMES.get(code, code), item["composite_score"],
         item["market_anchor"]["anchor_score"] if item.get("market_anchor") else None)
        for code, item in sectors.items()
        if item.get("composite_score") is not None
    ]
    score_name = "合成"
    if weekend and not scored_sectors:
        scored_sectors = [
            (SECTOR_NAMES.get(code, code), item["text_emotion_index"], None)
            for code, item in sectors.items() if item.get("text_emotion_index") is not None
        ]
        score_name = "文本极性"
    if len(scored_sectors) >= 2:
        scored_sectors.sort(key=lambda row: row[1], reverse=True)
        hottest = scored_sectors[0]
        coldest = scored_sectors[-1]
        spread = hottest[1] - coldest[1]
        if spread >= 25.0:
            style_desc = f"板块风格<b>显著分化</b>（极差 {spread:.1f} 分）"
        elif spread >= 12.0:
            style_desc = f"板块存在温和轮动（极差 {spread:.1f} 分）"
        else:
            balanced = "已评分风格情绪较为均衡" if weekend else "四大风格走势较为均衡"
            style_desc = f"{balanced}（极差 {spread:.1f} 分）"
        hot_anchor = f"、盘面锚 {hottest[2]:.2f}" if hottest[2] is not None else ""
        notes.append(
            f"风格温度：{style_desc}——最热为「<b>{html.escape(hottest[0])}</b>」（{score_name} {hottest[1]:.2f}{hot_anchor}），"
            f"最冷为「<b>{html.escape(coldest[0])}</b>」（{score_name} {coldest[1]:.2f}）。"
        )

    euph = summary.get("euphoria_ratio")
    panic = summary.get("panic_ratio")
    vol_flag = summary.get("volume_flag")
    baseline = summary.get("volume_baseline_days", 0)
    zscore = summary.get("volume_zscore_20d")
    vol_part = (
        f"20 日声量 Z-Score 为 <b>{zscore:+.2f}</b>（基准 {baseline} 日）"
        if zscore is not None
        else f"讨论声量处于冷启动预热期（已积累 {baseline}/5 个交易日基准）"
        if vol_flag == "WARMUP"
        else f"讨论声量状态：{FLAG_NAMES.get(vol_flag, '常态')}"
    )
    if euph is not None and panic is not None:
        notes.append(
            f"极端情绪与声量：狂热帖占比 <b>{euph * 100:.2f}%</b>，恐慌帖占比 <b>{panic * 100:.2f}%</b>；"
            f"{vol_part}。"
        )
    else:
        notes.append(f"声量概况：{vol_part}。")
    return notes


def _track_payload(reading: ThreeTrackReading) -> dict:
    anchor = reading.market_anchor
    return {
        "text_emotion_index": reading.text.text_emotion_index,
        "euphoria_ratio": reading.text.euphoria_ratio,
        "panic_ratio": reading.text.panic_ratio,
        "volume_zscore_20d": reading.volume.volume_zscore_20d,
        "volume_flag": reading.volume.flag.value if reading.volume.flag else None,
        "volume_baseline_days": reading.volume.baseline_days,
        "market_anchor": {"anchor_score": anchor.anchor_score, "available_at": anchor.available_at.isoformat()}
                         if anchor else None,
        "composite_score": reading.composite_score,
        "divergence_flags": [flag.value for flag in reading.divergence_flags],
        "post_count": reading.text.post_count,
        "scored_post_count": reading.text.scored_post_count,
        "effective_weights": dict(reading.text.effective_weights),
        "missing_automatic_platforms": list(reading.text.missing_automatic_platforms),
        "text_flags": [flag.value for flag in reading.text.flags],
    }


def _trend_point(entry: LedgerEntry) -> dict:
    return {
        "trading_date": entry.trading_date.isoformat(),
        "text_emotion_index": entry.text_emotion_index,
        "volume_zscore_20d": entry.volume_zscore_20d,
        "anchor_score": entry.anchor_score,
        "composite_score": entry.composite_score,
    }


def daily_summary(
    snapshot: MarketSnapshot, history: tuple[LedgerEntry, ...], audit_json: str, capture_flags: tuple[str, ...],
) -> dict:
    window = snapshot.audit.window
    broad = _track_payload(snapshot.broad_market)
    audit = json.loads(audit_json)
    scoring_mode = audit["scoring"]["scoring_mode"]
    status = list(broad["text_flags"]) + list(capture_flags)
    if scoring_mode == "DEGRADED_LEXICON":
        status.insert(0, scoring_mode)
    return {
        "schema_version": 2,
        "snapshot_id": window.snapshot_id,
        "market": window.market,
        "trading_date": window.trading_date,
        "session": window.session,
        "window_start": window.window_start.isoformat(),
        "cutoff_at": window.cutoff_at.isoformat(),
        "scoring_mode": scoring_mode,
        **broad,
        "sectors": {reading.text.sector.value: _track_payload(reading) for reading in snapshot.sectors},
        "status_flags": status,
        "history": [_trend_point(entry) for entry in history],
        "audit": audit,
    }


def _trend_svg(
    points: list[dict],
    series: tuple[tuple[str, str, str], ...],
    low: float,
    high: float,
    title: str,
    *,
    zones: tuple[tuple[float, float, str], ...] = (),
    guides: tuple[tuple[float, str, str], ...] = (),
    empty_message: str | None = None,
) -> str:
    left, top, width, height = 52, 18, 622, 134
    bottom = top + height

    def to_y(val: float) -> float:
        clamped = min(high, max(low, val))
        return top + (high - clamped) / (high - low) * height

    def to_x(idx: int) -> float:
        if len(points) == 1:
            return left + width / 2
        return left + idx * width / (len(points) - 1)

    marks: list[str] = []
    # Background regime bands
    for band_low, band_high, fill in zones:
        y1 = to_y(band_high)
        y2 = to_y(band_low)
        marks.append(f'<rect x="{left}" y="{y1:.1f}" width="{width}" height="{max(0.0, y2 - y1):.1f}" fill="{fill}"/>')

    # Axis frame & horizontal gridlines
    ticks = (low, (low + high) / 2, high)
    for value in ticks:
        y = to_y(value)
        stroke = "#cbd5e1" if value == (low + high) / 2 else "#e2e8f0"
        marks.append(f'<path d="M{left} {y:.1f}h{width}" stroke="{stroke}" stroke-width="1"/>'
                     f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end" fill="#64748b">{value:.0f}</text>')

    # Optional reference dashed guides (e.g., 20/80 or +1.5/-1.0)
    for g_val, g_color, g_label in guides:
        if low < g_val < high:
            y = to_y(g_val)
            marks.append(
                f'<path d="M{left} {y:.1f}h{width}" stroke="{g_color}" stroke-width="1" stroke-dasharray="4 4"/>'
                f'<text x="{left + width - 4}" y="{y - 4:.1f}" text-anchor="end" fill="{g_color}" '
                f'font-size="10">{html.escape(g_label)}</text>'
            )

    has_any_value = False
    single_day_labels: list[tuple[float, float, str, str]] = []
    for key, color, label in series:
        previous = None
        last_xy = None
        last_val = None
        for index, point in enumerate(points):
            value = point.get(key)
            if value is None:
                previous = None
                continue
            has_any_value = True
            x = to_x(index)
            y = to_y(value)
            if previous is not None:
                previous_x, previous_y = previous
                marks.append(
                    f'<path d="M{previous_x:.1f} {previous_y:.1f}L{x:.1f} {y:.1f}" '
                    f'stroke="{color}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>'
                )
            radius = 4.2 if index == len(points) - 1 else 2.8
            marks.append(
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{radius:.1f}" fill="{color}" '
                f'stroke="#ffffff" stroke-width="1.5"><title>'
                f'{html.escape(point["trading_date"])} · {html.escape(label)} {_number(value)}</title></circle>'
            )
            previous = (x, y)
            last_xy = (x, y)
            last_val = value
        if last_xy is not None and last_val is not None and len(points) == 1:
            single_day_labels.append((last_xy[1], last_xy[0], color, f"{label} {_number(last_val)}"))

    if single_day_labels:
        single_day_labels.sort(key=lambda item: item[0])
        placed_y: list[float] = []
        min_gap = 14.0
        for raw_y, lx, color, text in single_day_labels:
            y_pos = max(top + 10.0, raw_y + 4.0)
            if placed_y and y_pos - placed_y[-1] < min_gap:
                y_pos = placed_y[-1] + min_gap
            placed_y.append(y_pos)
        overflow = placed_y[-1] - (bottom - 4.0)
        if overflow > 0:
            placed_y = [max(top + 10.0, y_val - overflow) for y_val in placed_y]
        for (raw_y, lx, color, text), label_y in zip(single_day_labels, placed_y):
            marks.append(
                f'<path d="M{lx + 5:.1f} {raw_y:.1f}L{lx + 14:.1f} {label_y - 3:.1f}" '
                f'stroke="{color}" stroke-width="1" stroke-opacity="0.55"/>'
                f'<text x="{lx + 18:.1f}" y="{label_y:.1f}" fill="{color}" font-weight="600" font-size="11">'
                f'{html.escape(text)}</text>'
            )

    if not has_any_value and empty_message:
        cx = left + width / 2
        cy = top + height / 2
        marks.append(
            f'<rect x="{left + 70}" y="{cy - 22:.1f}" width="{width - 140}" height="44" rx="8" '
            f'fill="#f8fafc" stroke="#cbd5e1" stroke-dasharray="4 3"/>'
            f'<text x="{cx:.1f}" y="{cy + 4:.1f}" text-anchor="middle" fill="#475569" font-size="12">'
            f'{html.escape(empty_message)}</text>'
        )

    # X-axis labels
    if len(points) == 1:
        marks.append(
            f'<text x="{to_x(0):.1f}" y="{bottom + 20}" text-anchor="middle" fill="#475569">'
            f'{html.escape(points[0]["trading_date"])}（首日样本）</text>'
        )
    else:
        marks.append(f'<text x="{left}" y="{bottom + 20}" fill="#64748b">{html.escape(points[0]["trading_date"])}</text>')
        if len(points) >= 5:
            mid = len(points) // 2
            marks.append(
                f'<text x="{to_x(mid):.1f}" y="{bottom + 20}" text-anchor="middle" fill="#64748b">'
                f'{html.escape(points[mid]["trading_date"])}</text>'
            )
        marks.append(
            f'<text x="{left + width}" y="{bottom + 20}" text-anchor="end" fill="#475569" font-weight="600">'
            f'{html.escape(points[-1]["trading_date"])}</text>'
        )

    legend = "".join(
        f'<span class="legend-item"><i class="dot" style="background:{color}"></i>{html.escape(label)}</span>'
        for _, color, label in series
    )
    return (
        f'<div class="chart-card">'
        f'<div class="chart-head"><h3>{html.escape(title)}</h3><div class="legend">{legend}</div></div>'
        f'<svg viewBox="0 0 700 182" role="img" aria-label="{html.escape(title)}">{"".join(marks)}</svg>'
        f'</div>'
    )


def _anchor_display_name(market_code: str, symbol: str) -> str:
    return html.escape(ANCHOR_SYMBOL_NAMES.get(market_code, {}).get(symbol, symbol))


def _render_ticker_chip(item: dict) -> str:
    ticker = str(item.get("ticker", ""))
    name = US_TICKER_NAMES.get(ticker.upper())
    if name is None:
        upstream_name = item.get("name")
        if isinstance(upstream_name, str):
            upstream_name = upstream_name.strip()
            if upstream_name and upstream_name.casefold() != ticker.casefold():
                name = upstream_name

    ticker_code = f"${html.escape(ticker)}"
    label = f"<b>{ticker_code}</b>"
    if name is not None:
        label = f'<b>{html.escape(name)}</b> <span class="ticker-code">{ticker_code}</span>'
    mentions = html.escape(str(item.get("mentions", 0)))
    return f'<span class="ticker-chip">{label} <em>{mentions} 提及</em></span>'


def _render_sources_section(summary: dict, market_code: str) -> str:
    audit = summary.get("audit") or {}
    scoring = audit.get("scoring") or {}
    sources = scoring.get("sources") or {}
    weights = summary.get("effective_weights") or {}
    apewisdom = audit.get("apewisdom_heat") or {}

    platform_rows: list[str] = []
    ordered_platforms = sorted(
        set(sources.keys()) | set(weights.keys()),
        key=lambda key: (-float(weights.get(key, 0.0)), key),
    )
    for platform in ordered_platforms:
        info = sources.get(platform) or {}
        display_name, desc = PLATFORM_META.get(platform, (platform, "公开数据源"))
        weight = weights.get(platform)
        weight_pct = f"{weight * 100:.0f}%" if weight is not None else "0%（未计权）"
        bar_w = min(100.0, max(0.0, float(weight or 0.0) * 100.0))
        parsed_posts = info.get("parsed_posts", 0)
        batches = info.get("batches_loaded", 0)
        status_code = info.get("status", "VERIFIED" if weight else "SNAPSHOT_MISSING")
        status_label, status_tone = SOURCE_STATUS_LABELS.get(status_code, (status_code, "muted"))
        platform_rows.append(
            f'<tr>'
            f'<td><div class="plat-name">{html.escape(display_name)}</div>'
            f'<div class="sub-text">{html.escape(desc)}</div></td>'
            f'<td><span class="pill pill-{status_tone}">{html.escape(status_label)}</span></td>'
            f'<td class="num">'
            f'<div class="weight-cell"><span>{weight_pct}</span>'
            f'<div class="weight-track"><span style="width:{bar_w:.1f}%"></span></div></div></td>'
            f'<td class="num">{_int_fmt(parsed_posts)} 条</td>'
            f'<td class="num">{batches} 批</td>'
            f'</tr>'
        )

    funnel_items = [
        ("窗口有效帖", _int_fmt(scoring.get("eligible_posts", summary.get("post_count")))),
        ("精选打分帖", _int_fmt(scoring.get("selected_posts", summary.get("scored_post_count")))),
        ("日配额上限", _int_fmt(scoring.get("daily_limit"))),
        ("同文缓存复用", _int_fmt(scoring.get("deduplicated_same_text_count", 0))),
        ("重复抓取拦截", _int_fmt(scoring.get("duplicate_posts", 0))),
        ("防泄漏迟到剔除", _int_fmt(scoring.get("late_unavailable_count", 0))),
    ]
    funnel_html = "".join(
        f'<div class="stat-chip"><span>{label}</span><b>{val}</b></div>'
        for label, val in funnel_items
    )

    apewisdom_html = ""
    if market_code == "US" and apewisdom.get("ticker_count"):
        tickers = apewisdom.get("tickers") or []
        chips = "".join(_render_ticker_chip(item) for item in tickers[:10])
        apewisdom_html = (
            '<div class="heat-box">'
            '<div class="heat-title">Reddit 散户热度榜（ApeWisdom 独立参考，不计入文本极性权重）</div>'
            f'<div class="ticker-chips">{chips}</div></div>'
        )

    anchor_obs = (audit.get("anchor") or {}).get("eligible_observations") or []
    anchor_list = "、".join(_anchor_display_name(market_code, str(sym)) for sym in anchor_obs) or "暂无"
    if summary.get("session") == "weekend":
        anchor_footnote = "客观盘面锚：周末休市不采集"
        batch_label = "社交采集批次数"
    else:
        anchor_footnote = f"客观盘面锚已校验标的（{len(anchor_obs)} 个）：{anchor_list}"
        batch_label = "盘中批次数"

    return (
        '<section class="card">'
        '<div class="section-head"><div><h2>数据来源与采集透明度</h2>'
        '<p class="section-sub">所有帖子均经严格时点校验（published_at ≤ available_at ≤ cutoff_at），'
        '剔除重复抓取与晚于截止时刻的记录</p></div></div>'
        f'<div class="stat-grid">{funnel_html}</div>'
        '<div class="table-wrap"><table class="data-table">'
        '<thead><tr><th>数据源</th><th>状态</th><th class="num">文本有效权重</th>'
        f'<th class="num">原始解析帖数</th><th class="num">{batch_label}</th></tr></thead>'
        f'<tbody>{"".join(platform_rows)}</tbody></table></div>'
        f'{apewisdom_html}'
        f'<p class="footnote">{anchor_footnote}</p>'
        '</section>'
    )


def _render_methodology_details(market_code: str) -> str:
    meta = SECTOR_META.get(market_code, SECTOR_META["CN"])
    sector_dl = "".join(
        f'<div class="method-item">'
        f'<strong>{html.escape(SECTOR_NAMES[code])}（<code>{code}</code>）</strong>'
        f'<span>覆盖领域：{html.escape(meta[code]["scope"])}；</span>'
        f'<span>盘面锚：{html.escape(meta[code]["anchor"])}；</span>'
        f'<span>代表路由标的：{html.escape(meta[code]["tickers"])}。</span>'
        f'</div>'
        for code in SECTOR_ORDER
    )
    anchor_formula = (
        "A 股先计算各指数/ETF 当日涨跌幅，再乘以「当日成交量 / 近 20 日均量」（截断在 0.5–1.5 倍）放大放量信号；"
        "板块锚取「绝对涨跌」与「相对上证/沪深300 超额收益」的均值，按 50 + 1000 × 变动映射并截断至 0–100。"
        if market_code == "CN"
        else "美股大盘锚综合标普500 ETF 涨跌、CNN 恐慌贪婪指数、VIX 恐慌指数水平与 5 日变化以及四大风格相对强弱；"
             "板块锚取对应代表 ETF（纳指100 ETF / 金融板块 ETF / 公用事业 ETF / 罗素2000 ETF）"
             "的绝对涨跌与相对标普500 ETF 超额强弱均值映射至 0–100。"
    )
    return (
        '<section class="card method-card">'
        '<details>'
        '<summary><span>方法论与指标口径手册（点击展开：板块划分逻辑、盘面锚公式与背离规则）</span>'
        '<span class="summary-hint">展开 / 收起</span></summary>'
        '<div class="method-body">'
        '<div class="method-block">'
        '<h3>1. 为什么划分「大盘 + 四大对称风格板块」？</h3>'
        '<p>本系统不做千股噪音撒网，而是将全市场帖子分为「大盘宏观宽基（BROAD_MARKET）」与「四大宏观风格板块」，'
        '用来同时刻画整体风险偏好与内部资金轮动。帖子路由遵循三层优先级：① 股票/ETF 代码精确命中唯一板块；'
        '② 中英文行业关键词匹配（跨板块冲突时回落大盘）；③ 送审 DeepSeek 后结合全文语境做最终语义归类。</p>'
        f'<div class="method-list">{sector_dl}</div>'
        '</div>'
        '<div class="method-block">'
        '<h3>2. 三轨情绪指标与合成总分</h3>'
        '<ul class="method-ul">'
        '<li><b>轨① 社交文本极性（0–100）</b>：精选帖子经 DeepSeek（或降级双语词典）打分到 [-1, +1]，'
        '按平台有效权重加权并线性映射至 0–100（50 为中性，≥ 60 偏乐观，≥ 80 极度乐观，≤ 40 偏恐慌，≤ 20 极度恐慌）。</li>'
        '<li><b>轨② 20 日讨论声量（Z-Score）</b>：以近 20 个交易日全量有效帖数为基线计算标准分；'
        '仅衡量关注度冷热，不代表多空方向，因此不直接计入合成总分。历史不足 5 日标记为预热期（WARMUP）。</li>'
        f'<li><b>轨③ 客观盘面情绪锚（0–100）</b>：{anchor_formula}</li>'
        '<li><b>合成总分（0–100）</b>：<code>(社交文本极性 + 客观盘面锚) / 2</code>，双轨等权兼顾主观舆情与客观资金。</li>'
        '</ul>'
        '</div>'
        '<div class="method-block">'
        '<h3>3. 背离与极端情绪警示触发条件</h3>'
        '<ul class="method-ul">'
        '<li><b>社交过热 vs 盘面偏弱</b>：文本极性 ≥ 70 且 声量 Z-Score ≥ +1.0 且 盘面锚 ≤ 45。</li>'
        '<li><b>社交恐慌 vs 盘面韧性</b>：文本极性 ≤ 30 且 盘面锚 ≥ 55。</li>'
        '<li><b>极度狂热 / 极度恐慌</b>：文本极性 ≥ 80 或 ≤ 20（将联动 Bark 实时推送）。</li>'
        '</ul>'
        '</div>'
        '</div></details></section>'
    )


def render_daily_html(summary_json: str) -> str:
    """Render a published summary as standalone HTML with a raw JSON audit payload."""
    summary = json.loads(summary_json)
    day = html.escape(summary["trading_date"])
    market_code = summary["market"]
    market = {"US": "美股", "CN": "A 股"}[market_code]
    weekend = summary.get("session") == "weekend"
    title = f"{market}周日晚间情绪报告（开盘前瞻）" if weekend else f"{market}情绪日报"
    kicker = f"{market}周日晚间情绪报告 · 开盘前瞻" if weekend else f"{market}收盘情绪日报"
    heading = title if weekend else f"{market}市场情绪温度报告"
    session_note = '<span>周末休市 · 不计入 20 日交易日声量基线</span>' if weekend else ""
    anchor = summary["market_anchor"]
    anchor_score = anchor["anchor_score"] if anchor else None
    text_score = summary["text_emotion_index"]
    composite_score = summary["composite_score"]
    zscore = summary["volume_zscore_20d"]

    scoring_audit = (summary.get("audit") or {}).get("scoring") or {}
    scoring_mode = summary.get("scoring_mode", "UNKNOWN")
    model_name = scoring_audit.get("model_name") or ("双语词典" if scoring_mode == "DEGRADED_LEXICON" else "—")
    scoring_badge = (
        f'双语词典降级 <code>{html.escape(scoring_mode)}</code>'
        if scoring_mode == "DEGRADED_LEXICON"
        else f'DeepSeek 精评 · {html.escape(str(model_name))}'
        if scoring_mode == "DEEPSEEK"
        else f'评分模式 <code>{html.escape(str(scoring_mode))}</code>'
    )

    # Header status banners (keep all status_flags inside <header> for contract compatibility)
    status_items: list[str] = []
    for flag in summary["status_flags"]:
        if flag in DANGER_FLAGS:
            sev = "banner-danger"
            tag = "告警"
        elif flag in INFO_FLAGS:
            sev = "banner-info"
            tag = "提示"
        else:
            sev = "banner-warn"
            tag = "注意"
        status_items.append(f'<li class="status-item {sev}"><span class="status-tag">{tag}</span>'
                            f'<span>{_flag(flag)}</span></li>')
    status_html = f'<ul class="status-list">{"".join(status_items)}</ul>' if status_items else ""

    hero_score = text_score if weekend else composite_score
    hero_name = "大盘社交文本极性" if weekend else "大盘合成总分"
    hero_label, hero_tone = _score_band(hero_score)
    hero_pos = 50.0 if hero_score is None else min(100.0, max(0.0, hero_score))

    # Executive takeaways
    takeaways = "".join(f"<li>{item}</li>" for item in _build_takeaways(summary, market_code))

    # Four KPI cards
    text_label, text_tone = _score_band(text_score)
    anchor_label, anchor_tone = _score_band(anchor_score)
    comp_label, comp_tone = _score_band(composite_score)
    ratios = [_number(value * 100) + "%" if value is not None else "—"
              for value in (summary["euphoria_ratio"], summary["panic_ratio"])]
    volume_flag = summary["volume_flag"]
    if volume_flag == "VOLUME_SPIKE":
        vol_badge_text, vol_tone = "放量升温", "tone-warm"
    elif volume_flag == "VOLUME_COLD":
        vol_badge_text, vol_tone = "交投冷清", "tone-cool"
    elif volume_flag == "WARMUP":
        vol_badge_text, vol_tone = "预热积累", "tone-neutral"
    elif volume_flag == "NO_SOURCE_DATA":
        vol_badge_text, vol_tone = "无观测", "tone-none"
    else:
        vol_badge_text, vol_tone = "常态区间", "tone-neutral"
    volume_status = _flag(volume_flag) if volume_flag else "声量处于常态区间"
    anchor_description = ("周末休市，无盘面锚" if weekend
                          else html.escape(BROAD_ANCHOR_DESC.get(market_code, "客观行情强弱归一化")))
    comp_description = "周末休市，无合成总分" if weekend else "等权公式：(文本极性 + 盘面锚) / 2"

    metrics_html = (
        '<div class="metrics">'
        f'<div class="metric-card">'
        f'<div class="metric-top"><span class="metric-name">轨① 社交文本极性</span>'
        f'<span class="badge {text_tone}">{text_label}</span></div>'
        f'<div class="metric-val">{_number(text_score)}<small>/ 100</small></div>'
        f'{_score_bar_html(text_score)}'
        f'<div class="metric-foot">狂热 {ratios[0]} · 恐慌 {ratios[1]} · 精选 {_int_fmt(summary["scored_post_count"])} / {_int_fmt(summary["post_count"])} 帖</div>'
        f'</div>'

        f'<div class="metric-card">'
        f'<div class="metric-top"><span class="metric-name">轨② 20 日讨论声量</span>'
        f'<span class="badge {vol_tone}">{vol_badge_text}</span></div>'
        f'<div class="metric-val">{_number(zscore, signed=True)}<small>Z-Score</small></div>'
        f'<div class="metric-foot">基线 {summary["volume_baseline_days"]} / 20 日 · {volume_status}</div>'
        f'</div>'

        f'<div class="metric-card">'
        f'<div class="metric-top"><span class="metric-name">轨③ 客观盘面情绪锚</span>'
        f'<span class="badge {anchor_tone}">{anchor_label}</span></div>'
        f'<div class="metric-val">{_number(anchor_score)}<small>/ 100</small></div>'
        f'{_score_bar_html(anchor_score)}'
        f'<div class="metric-foot">{anchor_description}</div>'
        f'</div>'

        f'<div class="metric-card metric-card-primary">'
        f'<div class="metric-top"><span class="metric-name">大盘合成总分</span>'
        f'<span class="badge {comp_tone}">{comp_label}</span></div>'
        f'<div class="metric-val">{_number(composite_score)}<small>/ 100</small></div>'
        f'{_score_bar_html(composite_score)}'
        f'<div class="metric-foot">{comp_description}</div>'
        f'</div>'
        '</div>'
    )

    # Warnings & four sectors table (strictly 4 <th scope="row"> elements in the entire document!)
    warnings = [f'<li><span class="warn-scope">大盘</span><span>{_flag(flag)}</span></li>'
                for flag in summary["divergence_flags"]]
    sector_meta = SECTOR_META.get(market_code, SECTOR_META["CN"])
    sector_rows: list[str] = []
    sector_total_posts = 0
    for sector in SECTOR_ORDER:
        if sector not in summary["sectors"]:
            continue
        reading = summary["sectors"][sector]
        name = SECTOR_NAMES[sector]
        meta = sector_meta[sector]
        sector_anchor = reading["market_anchor"]
        s_anchor_val = sector_anchor["anchor_score"] if sector_anchor else None
        s_comp = reading["composite_score"]
        s_text = reading["text_emotion_index"]
        sector_score = s_text if weekend else s_comp
        s_band, s_tone = _score_band(sector_score)
        sector_text_value = "" if weekend else f'<div class="cell-main">{_number(s_text)}</div>'
        sector_anchor_note = "周末休市" if weekend else _anchor_hint(s_anchor_val)
        sector_total_posts += int(reading["post_count"])
        warnings.extend(
            f'<li><span class="warn-scope">{html.escape(name)}</span><span>{_flag(flag)}</span></li>'
            for flag in reading["divergence_flags"]
        )
        e_pct = _pct(reading.get("euphoria_ratio"))
        p_pct = _pct(reading.get("panic_ratio"))
        missing_plats = reading.get("missing_automatic_platforms") or []
        missing_note = (
            f'缺 {"、".join(PLATFORM_META.get(p, (p, ""))[0] for p in missing_plats)}'
            if missing_plats else "全自动源覆盖"
        )
        vol_cell = (
            _number(reading["volume_zscore_20d"], signed=True)
            if reading["volume_zscore_20d"] is not None
            else '<span class="muted">预热中</span>' if reading.get("volume_flag") == "WARMUP" else "—"
        )
        sector_rows.append(
            f'<tr>'
            f'<th scope="row">'
            f'<div class="sector-title">{html.escape(name)}</div>'
            f'<div class="sector-scope">{html.escape(meta["scope"])}</div>'
            f'<div class="sector-tags">'
            f'<span class="mini-tag">盘面锚：{html.escape(meta["anchor"])}</span>'
            f'<span class="mini-tag">路由：{html.escape(meta["tickers"])}</span>'
            f'</div>'
            f'</th>'
            f'<td class="num">'
            f'<div class="comp-cell"><span class="comp-num">{_number(sector_score)}</span>'
            f'<span class="badge {s_tone}">{s_band}</span></div>'
            f'{_score_bar_html(sector_score, compact=True)}'
            f'</td>'
            f'<td class="num">'
            f'{sector_text_value}'
            f'<div class="sub-text">狂热 {e_pct} · 恐慌 {p_pct}</div>'
            f'</td>'
            f'<td class="num">'
            f'<div class="cell-main">{_number(s_anchor_val)}</div>'
            f'<div class="sub-text">{sector_anchor_note}</div>'
            f'</td>'
            f'<td class="num">{vol_cell}</td>'
            f'<td class="num">'
            f'<div class="cell-main">{reading["scored_post_count"]} / {reading["post_count"]}</div>'
            f'<div class="sub-text">{html.escape(missing_note)}</div>'
            f'</td>'
            f'</tr>'
        )

    pre_routed = scoring_audit.get("sector_pre_routed_counts") or {}
    broad_pre_count = pre_routed.get("BROAD_MARKET")
    routing_summary = (
        f'全市场有效帖 {_int_fmt(summary["post_count"])} 条，其中大盘宽基预路由 {_int_fmt(broad_pre_count)} 条，'
        f'四大风格板块归集 {_int_fmt(sector_total_posts)} 条（其余为宏观/宽基讨论，归入大盘总池而不硬塞进单一板块）。'
        if broad_pre_count is not None
        else f'全市场有效帖 {_int_fmt(summary["post_count"])} 条，其中四大风格板块归集 {_int_fmt(sector_total_posts)} 条；'
             '宏观与宽基指数讨论归入大盘总池，不计入单一风格板块。'
    )

    if warnings:
        warning_html = f'<ul class="warn-list">{"".join(warnings)}</ul>'
    else:
        warning_html = (
            '<div class="ok-box">'
            '<div class="ok-title">✓ 本日未触发背离或极端情绪警示</div>'
            '<p class="ok-desc">监控规则：文本 ≥ 70 且放量但盘面 ≤ 45 触发过热背离；文本 ≤ 30 且盘面 ≥ 55 触发恐慌背离；'
            '文本 ≥ 80 或 ≤ 20 触发极端情绪告警。</p></div>'
        )

    # Trend charts (strictly 2 <svg> elements in the entire document!)
    points = [*summary["history"], {
        "trading_date": summary["trading_date"], "text_emotion_index": text_score,
        "volume_zscore_20d": zscore, "anchor_score": anchor_score,
        "composite_score": composite_score,
    }]
    score_chart = _trend_svg(
        points,
        (
            ("text_emotion_index", "#0f766e", "社交文本极性"),
            ("anchor_score", "#d97706", "客观盘面锚"),
            ("composite_score", "#2563eb", "合成总分"),
        ),
        0,
        100,
        "大盘情绪指数历史趋势（0–100）",
        zones=(
            (80, 100, "#fef2f2"),
            (60, 80, "#fff7ed"),
            (40, 60, "#ffffff"),
            (20, 40, "#f0f9ff"),
            (0, 20, "#eff6ff"),
        ),
        guides=(
            (80, "#dc2626", "80 极度乐观"),
            (20, "#2563eb", "20 极度恐慌"),
        ),
    )
    zvalues = [abs(point["volume_zscore_20d"]) for point in points if point["volume_zscore_20d"] is not None]
    bound = max(3.0, *zvalues) if zvalues else 3.0
    volume_empty = (
        f'声量基线冷启动预热中（已积累 {summary["volume_baseline_days"]} / 5 个交易日基准），满 5 日自动绘制 Z-Score 曲线'
        if summary["volume_flag"] == "WARMUP"
        else "近 20 日暂无可绘制的声量 Z-Score 数据点"
    )
    volume_chart = _trend_svg(
        points,
        (("volume_zscore_20d", "#7c3aed", "20 日声量 Z-Score"),),
        -bound,
        bound,
        "20 日讨论声量热度趋势（Z-Score）",
        guides=(
            (1.5, "#d97706", "+1.5 放量升温"),
            (-1.0, "#0284c7", "-1.0 交投冷清"),
        ),
        empty_message=volume_empty,
    )
    history_note = (
        f"当前已记录 {len(points)} / 21 个交易日样本"
        + ("（处于冷启动积累期，曲线将随每日收盘自动延展）" if len(points) < 5 else "")
    )
    if weekend:
        history_note = f"历史背景为 {len(summary['history'])} 个交易日，最末点为本周日社交观测"
    metrics_heading = "周末大盘情绪指标" if weekend else "大盘三轨与合成总分"
    metrics_subtitle = (
        "社交文本极性与近 20 个交易日声量对照"
        if weekend else "三轨并行观察：主观社交文本极性（轨①）× 讨论关注热度（轨②）× 客观盘面资金锚（轨③）"
    )
    sector_score_column = "文本极性" if weekend else "合成总分"
    sector_text_column = "极端情绪占比" if weekend else "文本极性"
    trend_heading = "近 20 个历史交易日及本周日趋势" if weekend else "近 20 个历史交易日及本日趋势"

    sources_section = _render_sources_section(summary, market_code)
    methodology_section = _render_methodology_details(market_code)
    window_human = _format_window(summary["window_start"], summary["cutoff_at"])
    audit_json = summary_json.strip().replace("<", "\\u003c")

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title} · {day}</title>
  <style>
    :root {{
      --bg: #f1f5f9;
      --surface: #ffffff;
      --border: #e2e8f0;
      --text: #0f172a;
      --muted: #475569;
      --subtle: #64748b;
      --accent: #0f766e;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 24px 16px 48px;
      background: var(--bg);
      color: var(--text);
      font: 15px/1.6 "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Segoe UI", system-ui, -apple-system, sans-serif;
      -webkit-font-smoothing: antialiased;
    }}
    .wrap {{ max-width: 1040px; margin: 0 auto; }}
    header.hero {{
      background: linear-gradient(135deg, #0f172a 0%, #1e293b 58%, #164e63 100%);
      color: #f8fafc;
      border-radius: 16px;
      padding: 24px 28px;
      box-shadow: 0 10px 30px rgba(15, 23, 42, 0.14);
    }}
    .hero-grid {{
      display: grid;
      grid-template-columns: minmax(0, 1fr) 260px;
      gap: 20px;
      align-items: center;
    }}
    .kicker {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      font-size: 12px;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      color: #bae6fd;
      background: rgba(14, 165, 233, 0.16);
      border: 1px solid rgba(186, 230, 253, 0.25);
      border-radius: 999px;
      padding: 3px 11px;
    }}
    h1 {{ margin: 10px 0 8px; font-size: 28px; line-height: 1.2; font-weight: 700; letter-spacing: -0.01em; }}
    .hero-meta {{ display: flex; flex-wrap: wrap; gap: 8px 18px; font-size: 13px; color: #cbd5e1; }}
    .hero-meta code {{
      color: #fef08a;
      background: rgba(255, 255, 255, 0.1);
      padding: 1px 6px;
      border-radius: 4px;
      font-size: 12px;
    }}
    .hero-score {{
      background: rgba(255, 255, 255, 0.09);
      border: 1px solid rgba(255, 255, 255, 0.16);
      border-radius: 12px;
      padding: 16px 18px;
    }}
    .hero-score-label {{ display: flex; justify-content: space-between; align-items: center; font-size: 13px; color: #cbd5e1; }}
    .hero-score-num {{
      margin: 6px 0 10px;
      font-size: 38px;
      font-weight: 800;
      line-height: 1;
      font-variant-numeric: tabular-nums;
      color: #ffffff;
    }}
    .hero-score-num small {{ font-size: 14px; font-weight: 500; color: #94a3b8; margin-left: 4px; }}
    .gauge-track {{
      position: relative;
      height: 8px;
      border-radius: 999px;
      background: linear-gradient(90deg, #2563eb 0%, #38bdf8 25%, #94a3b8 50%, #f97316 75%, #dc2626 100%);
    }}
    .gauge-pin {{
      position: absolute;
      top: -4px;
      width: 16px;
      height: 16px;
      margin-left: -8px;
      border-radius: 50%;
      background: #ffffff;
      border: 3px solid #0f172a;
      box-shadow: 0 1px 4px rgba(0, 0, 0, 0.35);
    }}
    .gauge-labels {{ display: flex; justify-content: space-between; font-size: 11px; color: #94a3b8; margin-top: 6px; }}
    .status-list {{
      list-style: none;
      margin: 16px 0 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }}
    .status-item {{
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      padding: 8px 12px;
      border-radius: 8px;
      font-size: 13px;
    }}
    .banner-info {{ background: rgba(148, 163, 184, 0.16); color: #e2e8f0; border: 1px solid rgba(148, 163, 184, 0.28); }}
    .banner-warn {{ background: rgba(245, 158, 11, 0.2); color: #fef3c7; border: 1px solid rgba(251, 191, 36, 0.45); }}
    .banner-danger {{ background: rgba(220, 38, 38, 0.26); color: #fee2e2; border: 1px solid rgba(248, 113, 113, 0.55); }}
    .status-tag {{
      font-size: 11px;
      font-weight: 700;
      padding: 1px 7px;
      border-radius: 999px;
      background: rgba(255, 255, 255, 0.18);
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 20px 24px;
      margin-top: 16px;
      box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
    }}
    .section-head {{
      display: flex;
      justify-content: space-between;
      align-items: flex-end;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 14px;
    }}
    h2 {{ margin: 0; font-size: 18px; line-height: 1.3; font-weight: 700; color: var(--text); }}
    h3 {{ margin: 0 0 8px; font-size: 15px; font-weight: 600; color: var(--text); }}
    .section-sub {{ margin: 4px 0 0; font-size: 13px; color: var(--subtle); }}
    .takeaway-card {{ border-left: 4px solid var(--accent); background: #f8fafc; }}
    .takeaway-list {{ margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 6px; color: #1e293b; }}
    .metrics {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }}
    .metric-card {{
      background: #f8fafc;
      border: 1px solid #e2e8f0;
      border-radius: 12px;
      padding: 14px 16px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 8px;
    }}
    .metric-card-primary {{ background: #f0fdfa; border-color: #99f6e4; }}
    .metric-top {{ display: flex; justify-content: space-between; align-items: center; gap: 6px; }}
    .metric-name {{ font-size: 13px; font-weight: 600; color: var(--muted); }}
    .metric-val {{
      font-size: 30px;
      font-weight: 800;
      line-height: 1.1;
      font-variant-numeric: tabular-nums;
      color: var(--text);
    }}
    .metric-val small {{ font-size: 12px; font-weight: 500; color: var(--subtle); margin-left: 4px; }}
    .metric-foot {{ font-size: 12px; color: var(--subtle); line-height: 1.45; }}
    .badge {{
      display: inline-block;
      font-size: 11px;
      font-weight: 700;
      padding: 2px 8px;
      border-radius: 999px;
      white-space: nowrap;
    }}
    .tone-hot {{ background: #fee2e2; color: #b91c1c; }}
    .tone-warm {{ background: #ffedd5; color: #c2410c; }}
    .tone-neutral {{ background: #e2e8f0; color: #334155; }}
    .tone-cool {{ background: #e0f2fe; color: #0369a1; }}
    .tone-cold {{ background: #dbeafe; color: #1d4ed8; }}
    .tone-none {{ background: #f1f5f9; color: #64748b; }}
    .meter {{
      position: relative;
      height: 7px;
      border-radius: 999px;
      background: #e2e8f0;
      overflow: hidden;
    }}
    .meter-sm {{ height: 5px; margin-top: 6px; }}
    .meter-fill {{ display: block; height: 100%; border-radius: 999px; }}
    .meter-mid {{
      position: absolute;
      left: 50%;
      top: 0;
      bottom: 0;
      width: 1px;
      background: rgba(15, 23, 42, 0.25);
    }}
    .code-tag {{
      font-family: ui-monospace, "Cascadia Code", Consolas, monospace;
      font-size: 11px;
      padding: 1px 6px;
      border-radius: 4px;
      background: rgba(100, 116, 139, 0.14);
      overflow-wrap: anywhere;
    }}
    .ok-box {{
      background: #f0fdf4;
      border: 1px solid #bbf7d0;
      border-radius: 10px;
      padding: 12px 16px;
    }}
    .ok-title {{ font-weight: 700; color: #166534; font-size: 14px; }}
    .ok-desc {{ margin: 4px 0 0; font-size: 12.5px; color: #15803d; }}
    .warn-list {{ list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }}
    .warn-list li {{
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      padding: 10px 14px;
      border-radius: 10px;
      background: #fef2f2;
      border: 1px solid #fecaca;
      color: #991b1b;
      font-size: 13.5px;
    }}
    .warn-scope {{
      font-weight: 700;
      font-size: 12px;
      padding: 2px 8px;
      border-radius: 6px;
      background: #dc2626;
      color: #ffffff;
    }}
    .info-callout {{
      background: #f8fafc;
      border: 1px solid #e2e8f0;
      border-radius: 10px;
      padding: 10px 14px;
      font-size: 13px;
      color: #334155;
      margin-bottom: 14px;
    }}
    .table-wrap {{ overflow-x: auto; }}
    table.data-table {{ width: 100%; min-width: 680px; border-collapse: collapse; }}
    table.data-table th, table.data-table td {{
      text-align: left;
      padding: 12px 10px;
      border-bottom: 1px solid var(--border);
      vertical-align: top;
    }}
    table.data-table thead th {{
      font-size: 12px;
      font-weight: 700;
      color: var(--subtle);
      background: #f8fafc;
      border-top: 1px solid var(--border);
      white-space: nowrap;
    }}
    table.data-table tbody tr:last-child th,
    table.data-table tbody tr:last-child td {{ border-bottom: none; }}
    .num {{ text-align: right !important; font-variant-numeric: tabular-nums; white-space: nowrap; }}
    .sector-title {{ font-size: 15px; font-weight: 700; color: var(--text); }}
    .sector-scope {{ font-size: 12.5px; font-weight: 400; color: var(--muted); margin-top: 2px; }}
    .sector-tags {{ display: flex; flex-wrap: wrap; gap: 5px; margin-top: 6px; }}
    .mini-tag {{
      font-size: 11px;
      font-weight: 500;
      color: #334155;
      background: #f1f5f9;
      border: 1px solid #e2e8f0;
      border-radius: 5px;
      padding: 1px 6px;
    }}
    .comp-cell {{ display: flex; align-items: center; justify-content: flex-end; gap: 6px; }}
    .comp-num {{ font-size: 17px; font-weight: 800; color: var(--text); }}
    .cell-main {{ font-size: 15px; font-weight: 600; color: var(--text); }}
    .sub-text {{ font-size: 11.5px; color: var(--subtle); margin-top: 2px; font-weight: 400; }}
    .muted {{ color: #94a3b8; font-size: 12.5px; }}
    .table-notes {{
      margin-top: 12px;
      padding-top: 10px;
      border-top: 1px dashed var(--border);
      font-size: 12.5px;
      color: var(--subtle);
      display: flex;
      flex-direction: column;
      gap: 4px;
    }}
    .chart-stack {{ display: grid; grid-template-columns: 1fr; gap: 14px; }}
    .chart-card {{
      background: #fbfdff;
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 14px 16px 10px;
    }}
    .chart-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 6px;
    }}
    .chart-head h3 {{ margin: 0; font-size: 14px; color: #1e293b; }}
    .legend {{ display: flex; flex-wrap: wrap; gap: 12px; font-size: 12px; color: var(--muted); }}
    .legend-item {{ display: inline-flex; align-items: center; gap: 5px; }}
    .dot {{ display: inline-block; width: 8px; height: 8px; border-radius: 50%; }}
    svg {{ width: 100%; height: auto; display: block; font-size: 11px; }}
    svg path {{ fill: none; }}
    .stat-grid {{
      display: grid;
      grid-template-columns: repeat(6, minmax(0, 1fr));
      gap: 8px;
      margin-bottom: 14px;
    }}
    .stat-chip {{
      background: #f8fafc;
      border: 1px solid var(--border);
      border-radius: 9px;
      padding: 8px 10px;
      text-align: center;
    }}
    .stat-chip span {{ display: block; font-size: 11.5px; color: var(--subtle); }}
    .stat-chip b {{ display: block; font-size: 16px; margin-top: 2px; font-variant-numeric: tabular-nums; }}
    .plat-name {{ font-weight: 600; color: var(--text); font-size: 14px; }}
    .pill {{
      display: inline-block;
      font-size: 11.5px;
      font-weight: 600;
      padding: 2px 8px;
      border-radius: 999px;
      white-space: nowrap;
    }}
    .pill-ok {{ background: #dcfce7; color: #166534; }}
    .pill-muted {{ background: #f1f5f9; color: #64748b; }}
    .pill-warn {{ background: #fef3c7; color: #92400e; }}
    .pill-danger {{ background: #fee2e2; color: #b91c1c; }}
    .weight-cell {{ display: flex; flex-direction: column; align-items: flex-end; gap: 4px; }}
    .weight-track {{ width: 78px; height: 5px; background: #e2e8f0; border-radius: 999px; overflow: hidden; }}
    .weight-track span {{ display: block; height: 100%; background: #0f766e; border-radius: 999px; }}
    .heat-box {{
      margin-top: 14px;
      padding: 12px 14px;
      background: #fffbeb;
      border: 1px solid #fde68a;
      border-radius: 10px;
    }}
    .heat-title {{ font-size: 13px; font-weight: 700; color: #92400e; margin-bottom: 8px; }}
    .ticker-chips {{ display: flex; flex-wrap: wrap; gap: 6px; }}
    .ticker-chip {{
      font-size: 12px;
      padding: 3px 9px;
      border-radius: 999px;
      background: #ffffff;
      border: 1px solid #fcd34d;
      color: #78350f;
    }}
    .ticker-code {{ color: #92400e; font-size: 11px; }}
    .ticker-chip em {{ font-style: normal; color: #b45309; margin-left: 3px; }}
    .footnote {{ margin: 12px 0 0; font-size: 12px; color: var(--subtle); }}
    .method-card {{ padding: 0; overflow: hidden; }}
    .method-card details summary {{
      list-style: none;
      cursor: pointer;
      padding: 16px 24px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-weight: 600;
      font-size: 14.5px;
      color: #1e293b;
      background: #f8fafc;
    }}
    .method-card details summary::-webkit-details-marker {{ display: none; }}
    .summary-hint {{ font-size: 12px; color: var(--accent); font-weight: 600; }}
    .method-body {{ padding: 18px 24px 22px; border-top: 1px solid var(--border); display: flex; flex-direction: column; gap: 16px; }}
    .method-block p {{ margin: 0 0 8px; font-size: 13.5px; color: var(--muted); }}
    .method-list {{ display: flex; flex-direction: column; gap: 6px; font-size: 13px; color: #334155; }}
    .method-item {{ background: #f8fafc; padding: 8px 12px; border-radius: 8px; border: 1px solid #e2e8f0; }}
    .method-item strong {{ color: var(--text); margin-right: 4px; }}
    .method-ul {{ margin: 0; padding-left: 18px; font-size: 13px; color: var(--muted); display: flex; flex-direction: column; gap: 5px; }}
    @media (max-width: 860px) {{
      .hero-grid {{ grid-template-columns: 1fr; }}
      .metrics {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
      .stat-grid {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }}
    }}
    @media (max-width: 540px) {{
      body {{ padding: 12px 10px 32px; }}
      header.hero, .card {{ padding: 16px; }}
      .metrics {{ grid-template-columns: 1fr; }}
      .stat-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    }}
    @media print {{
      body {{ background: #ffffff; padding: 0; }}
      header.hero {{ box-shadow: none; }}
      .card {{ break-inside: avoid; box-shadow: none; }}
    }}
  </style>
</head>
<body>
<div class="wrap">
  <header class="hero">
    <div class="hero-grid">
      <div>
        <span class="kicker">{kicker} · {html.escape(market_code)} · <time datetime="{day}">{day}</time></span>
        <h1>{heading}</h1>
        <div class="hero-meta">
          <span>观察窗口：{window_human}</span>
          <span>评分引擎：{scoring_badge}</span>{session_note}
        </div>
      </div>
      <div class="hero-score">
        <div class="hero-score-label">
          <span>{hero_name}</span>
          <span class="badge {hero_tone}">{hero_label}</span>
        </div>
        <div class="hero-score-num">{_number(hero_score)}<small>/ 100</small></div>
        <div class="gauge-track"><span class="gauge-pin" style="left:{hero_pos:.1f}%"></span></div>
        <div class="gauge-labels"><span>0 恐慌</span><span>50 中性</span><span>100 狂热</span></div>
      </div>
    </div>
    {status_html}
  </header>

  <section class="card takeaway-card">
    <div class="section-head"><div><h2>今日核心解读</h2></div></div>
    <ul class="takeaway-list">{takeaways}</ul>
  </section>

  <section class="card">
    <div class="section-head">
      <div>
        <h2>{metrics_heading}</h2>
        <p class="section-sub">{metrics_subtitle}</p>
      </div>
    </div>
    {metrics_html}
  </section>

  <section class="card">
    <div class="section-head"><div><h2>背离与极端情绪警示</h2></div></div>
    {warning_html}
  </section>

  <section class="card">
    <div class="section-head">
      <div>
        <h2>四大风格板块温度与划分说明</h2>
        <p class="section-sub">聚焦四大对称宏观风格，通过「代码精确匹配 + 行业关键词预路由 + DeepSeek 语义归类」追踪内部资金与情绪轮动</p>
      </div>
    </div>
    <div class="info-callout">{routing_summary}</div>
    <div class="table-wrap"><table class="data-table">
      <thead>
        <tr>
          <th>风格板块与覆盖定义</th>
          <th class="num">{sector_score_column}</th>
          <th class="num">{sector_text_column}</th>
          <th class="num">客观盘面锚</th>
          <th class="num">20 日声量</th>
          <th class="num">打分 / 有效帖</th>
        </tr>
      </thead>
      <tbody>{"".join(sector_rows)}</tbody>
    </table></div>
    <div class="table-notes">
      <div>• <b>为什么盘面锚会达到 100 或 20 左右？</b>盘面锚衡量代表指数/ETF 的量价涨跌与相对大盘超额强弱（50 为中性，放量领涨触顶 100，明显跑输落至 20–30 区间）。</div>
      <div>• <b>“打分 / 有效帖”含义：</b>分母为窗口内归入该板块的全部有效帖（全量计入声量统计），分子为按「每板块保底配额 + 平台权重」精选送入模型打分的代表帖子数。</div>
    </div>
  </section>

  <section class="card">
    <div class="section-head">
      <div>
        <h2>{trend_heading}</h2>
        <p class="section-sub">{history_note}</p>
      </div>
    </div>
    <div class="chart-stack">{score_chart}{volume_chart}</div>
  </section>

  {sources_section}
  {methodology_section}
</div>
<script id="emotion-index-audit" type="application/json">{audit_json}</script>
</body>
</html>
"""
