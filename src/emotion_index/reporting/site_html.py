"""Render the static light-theme dual-market Emotion Index dashboard HTML."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timezone
from html import escape
import json
from math import isfinite
from typing import Any

from emotion_index.domain.catalog import (
    ANCHOR_SYMBOL_NAMES,
    BEIJING_TZ,
    DANGER_FLAGS,
    FLAG_NAMES,
    INFO_FLAGS,
    PLATFORM_META,
    SECTOR_EN_NAMES,
    SECTOR_NAMES,
    SECTOR_ORDER,
)
from emotion_index.domain.industry_mapping import format_dragon_tiger_display
from emotion_index.reporting.site_assets import FAVICON_DATA_URI, PLOTLY_CDN_URL, SITE_CSS, SITE_JS

_PLATFORM_STATUS_MAP: dict[str, tuple[str, str]] = {
    "VERIFIED": ("已校验", "st-ok"),
    "SNAPSHOT_MISSING": ("未提供", "st-muted"),
    "SNAPSHOT_AFTER_CUTOFF": ("晚于截止", "st-warn"),
    "SNAPSHOT_INVALID": ("快照异常", "st-danger"),
    "SNAPSHOT_UNREADABLE_OR_INVALID": ("无法解析", "st-danger"),
    "WEEKEND_MARKET_CLOSED": ("周末休市", "st-info"),
}
_MARKET_LABEL = {"US": "美股", "CN": "A 股"}


def _e(value: Any) -> str:
    return escape("" if value is None else str(value), quote=True)


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def _temp_band(score: Any) -> tuple[str, str]:
    if not _is_num(score):
        return ("暂无数据", "temp-none")
    val = float(score)
    if val >= 80.0:
        return ("极度乐观", "temp-hot")
    if val >= 60.0:
        return ("偏乐观", "temp-warm")
    if val >= 40.0:
        return ("中性", "temp-neutral")
    if val >= 20.0:
        return ("偏恐慌", "temp-cool")
    return ("极度恐慌", "temp-cold")


def _fmt_score(value: Any) -> str:
    return f"{float(value):.2f}" if _is_num(value) else "—"


def _fmt_signed(value: Any, suffix: str = "") -> str:
    if not _is_num(value):
        return "—"
    num = 0.0 if abs(float(value)) < 1e-9 else float(value)
    return f"{num:+.2f}{suffix}"


def _fmt_pct(value: Any, digits: int = 1) -> str:
    return f"{float(value) * 100:.{digits}f}%" if _is_num(value) else "—"


def _fmt_int(value: Any) -> str:
    return f"{int(round(float(value))):,}" if _is_num(value) else "—"


def _fmt_zh_count(value: Any) -> str:
    if not _is_num(value):
        return "—"
    n = float(value)
    if abs(n) >= 1e12:
        return f"{n / 1e12:.2f}".rstrip("0").rstrip(".") + "万亿"
    if abs(n) >= 1e8:
        return f"{n / 1e8:.2f}".rstrip("0").rstrip(".") + "亿"
    if abs(n) >= 1e4:
        return f"{n / 1e4:.1f}".rstrip("0").rstrip(".") + "万"
    return f"{int(round(n)):,}"


def _sector_tag_html(sec_code: Any) -> str:
    code = str(sec_code or "").strip()
    if code == "BROAD_MARKET":
        return '<span class="micro-tag is-broad">大盘宽基</span>'
    if code in SECTOR_NAMES:
        return f'<span class="micro-tag is-sector">{_e(SECTOR_NAMES[code])}</span>'
    return '<span class="micro-tag is-unclassified">其他/未归类</span>'


def _render_direction_bar(breakdown: Any, *, show_sample_badge: bool = False) -> str:
    if not isinstance(breakdown, Mapping):
        return ""
    scored = breakdown.get("scored_count")
    if not _is_num(scored) or int(round(float(scored))) <= 0:
        return ""
    r_bull = breakdown.get("bullish_ratio")
    r_neut = breakdown.get("neutral_ratio")
    r_bear = breakdown.get("bearish_ratio")
    if not (_is_num(r_bull) and _is_num(r_neut) and _is_num(r_bear)):
        return ""
    b = max(0.0, min(1.0, float(r_bull)))
    n = max(0.0, min(1.0, float(r_neut)))
    s = max(0.0, min(1.0, float(r_bear)))
    total = b + n + s
    if total <= 0.0:
        return ""
    wb, wn, ws = (b / total * 100.0), (n / total * 100.0), (s / total * 100.0)
    scored_int = int(round(float(scored)))
    low_sample_html = (
        '<span class="dir-sample-warn">样本偏少</span>'
        if show_sample_badge and scored_int < 15
        else ""
    )
    segs = []
    if wb > 0.0:
        segs.append(f'<span class="dir-seg is-bull" style="width:{wb:.2f}%"></span>')
    if wn > 0.0:
        segs.append(f'<span class="dir-seg is-neut" style="width:{wn:.2f}%"></span>')
    if ws > 0.0:
        segs.append(f'<span class="dir-seg is-bear" style="width:{ws:.2f}%"></span>')
    return (
        '<div class="dir-bar-wrap">'
        '<div class="dir-bar-head">'
        '<span class="dir-bar-label">日频多空分布</span>'
        f'<span class="dir-sample-meta"><span class="dir-sample-n tabular">{scored_int:,} 帖</span>{low_sample_html}</span>'
        "</div>"
        f'<div class="dir-bar-track" role="img" aria-label="看多 {round(b * 100)}%、中性 {round(n * 100)}%、看空 {round(s * 100)}%">'
        f'{"".join(segs)}'
        "</div>"
        '<div class="dir-bar-readout">'
        f'<span class="dir-stat is-bull"><i class="dir-dot"></i>看多 <strong>{round(b * 100)}%</strong></span>'
        '<span class="dir-sep">·</span>'
        f'<span class="dir-stat is-neut"><i class="dir-dot"></i>中性 <strong>{round(n * 100)}%</strong></span>'
        '<span class="dir-sep">·</span>'
        f'<span class="dir-stat is-bear"><i class="dir-dot"></i>看空 <strong>{round(s * 100)}%</strong></span>'
        "</div>"
        "</div>"
    )


def _fmt_beijing_time(iso_stamp: Any) -> str:
    if not isinstance(iso_stamp, str) or not iso_stamp.strip():
        return "—"
    cleaned = iso_stamp.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return iso_stamp.replace("T", " ")[:16]
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    bj = parsed.astimezone(BEIJING_TZ)
    return f"{bj.strftime('%Y-%m-%d %H:%M')} 北京时间"


def _session_day_label(trading_date: str | None, session: str | None) -> str:
    if not trading_date:
        return "暂无"
    if session != "weekend":
        return f"{trading_date} 收盘"
    try:
        wd = date.fromisoformat(trading_date).weekday()
    except ValueError:
        return f"{trading_date} 周末"
    if wd == 6:
        return f"{trading_date} 周日"
    if wd == 5:
        return f"{trading_date} 周六"
    return f"{trading_date} 周末"


def _td(label: str, inner_html: str, *, num: bool = False) -> str:
    cls = ' class="num"' if num else ""
    return f'<td data-label="{_e(label)}"{cls}><div class="td-val">{inner_html}</div></td>'


def _gauge_html(score: Any, tone_cls: str) -> str:
    if not _is_num(score):
        return (
            '<div class="temp-gauge">'
            '<div class="temp-gauge-track" style="opacity:0.25"></div>'
            '<div class="temp-gauge-scale"><span>0 冰点</span><span>50 中性</span><span>100 过热</span></div>'
            "</div>"
        )
    pct = max(0.0, min(100.0, float(score)))
    return (
        f'<div class="temp-gauge {tone_cls}">'
        f'<div class="temp-gauge-track"><span class="temp-gauge-marker" style="left:{pct:.1f}%"></span></div>'
        '<div class="temp-gauge-scale"><span>0 冰点</span><span>50 中性</span><span>100 过热</span></div>'
        "</div>"
    )


def _divergence_text(text_score: Any, anchor_score: Any, *, is_weekend: bool) -> str:
    if is_weekend:
        return "周末休市无盘面锚校验，仅反映社媒讨论温度。"
    if not _is_num(text_score) and not _is_num(anchor_score):
        return "文本与盘面样本均不足，暂无法判断共振方向。"
    if not _is_num(text_score):
        return "缺少有效社媒文本样本，当前仅见盘面锚读数。"
    if not _is_num(anchor_score):
        return "缺少盘面锚行情，当前仅反映社交文本情绪。"
    gap = float(text_score) - float(anchor_score)
    if gap >= 10.0:
        return f"舆情高于盘面 +{gap:.1f} 分，呈现情绪偏热背离，需留意预期透支。"
    if gap <= -10.0:
        return f"舆情低于盘面 {gap:.1f} 分，情绪偏冷但盘面有韧性，关注反向修复。"
    return f"舆情与盘面差值 {gap:+.1f} 分，二者基本共振一致。"


def _explain_composite(snap: Mapping[str, Any]) -> str:
    is_weekend = snap.get("session") == "weekend"
    text = snap.get("text_emotion_index")
    score = snap.get("composite_score")
    anchor = snap.get("anchor_score")
    if is_weekend:
        if _is_num(text):
            label, _ = _temp_band(text)
            return f"周末休市无盘面锚，暂不合成总分；社交文本极性 {float(text):.1f} 分（{label}）。"
        return "周末休市无盘面锚，且社媒有效样本不足。"
    if not _is_num(score):
        return "有效数据不足，暂未生成当日合成总分。"
    label, _ = _temp_band(score)
    return f"处于{label}区间（{float(score):.1f} 分）；{_divergence_text(text, anchor, is_weekend=False)}"


def _explain_text_polarity(snap: Mapping[str, Any]) -> str:
    text = snap.get("text_emotion_index")
    if not _is_num(text):
        return "当前窗口内社媒有效文本不足，暂无极性读数。"
    label, _ = _temp_band(text)
    euph, panic = snap.get("euphoria_ratio"), snap.get("panic_ratio")
    if _is_num(euph) and _is_num(panic):
        tail = f"狂热帖 {_fmt_pct(euph)}、恐慌帖 {_fmt_pct(panic)}。"
    else:
        tail = "极端情绪占比暂缺。"
    return f"社媒讨论处于{label}区（{float(text):.1f} 分），{tail}"


def _explain_anchor(snap: Mapping[str, Any]) -> str:
    if snap.get("session") == "weekend":
        return "周末交易所休市，盘面锚暂停更新，待下个交易日收盘恢复。"
    anchor = snap.get("anchor_score")
    if not _is_num(anchor):
        return "本日盘面锚行情未就绪或暂不可用。"
    label, _ = _temp_band(anchor)
    return (
        f"客观盘面处于{label}区（{float(anchor):.1f} 分）；"
        f"{_divergence_text(snap.get('text_emotion_index'), anchor, is_weekend=False)}"
    )


def _explain_volume(snap: Mapping[str, Any]) -> str:
    z = snap.get("volume_zscore_20d")
    if not _is_num(z):
        flag = snap.get("volume_flag")
        reason = FLAG_NAMES.get(flag, "历史基线累积中") if isinstance(flag, str) else "历史基线累积中"
        return f"{reason}；本期共采集 {_fmt_int(snap.get('post_count'))} 条有效帖。"
    zv = float(z)
    if zv >= 1.5:
        return f"声量显著放大（{zv:+.2f}σ），资金与散户关注度急剧升温。"
    if zv <= -1.0:
        return f"声量明显冷清（{zv:+.2f}σ），场内讨论活跃度低于近 20 日常态。"
    return f"讨论声量相对近 20 日均值波动平稳（{zv:+.2f}σ），未出现异常放量或冰点。"


def _explain_sector(sec: Mapping[str, Any], *, is_weekend: bool) -> str:
    score = sec.get("text_emotion_index") if is_weekend else sec.get("composite_score")
    if not _is_num(score):
        return "周末休市且该风格社媒样本不足。" if is_weekend else "该风格当日有效数据不足，暂缺温度判断。"
    label, _ = _temp_band(score)
    prefix = f"周末社媒处于{label}区（{float(score):.1f} 分）" if is_weekend else f"处于{label}区（{float(score):.1f} 分）"
    return f"{prefix}；{_divergence_text(sec.get('text_emotion_index'), sec.get('anchor_score'), is_weekend=is_weekend)}"


def _explainer(what: str, now: str, tone_cls: str) -> str:
    return (
        f'<div class="explainer {tone_cls}">'
        f'<p><span class="exp-tag exp-tag-what">看什么</span><span class="exp-text">{_e(what)}</span></p>'
        f'<p><span class="exp-tag exp-tag-now">当前</span><span class="exp-text">{_e(now)}</span></p>'
        "</div>"
    )


def _scoring_mode_badge(mode: Any) -> str:
    if mode == "DEEPSEEK":
        return '<span class="badge st-ok">DeepSeek 语义打分</span>'
    if mode == "DEGRADED_LEXICON":
        return '<span class="badge st-danger">词典降级告警 · DEGRADED_LEXICON</span>'
    if mode == "LEXICON":
        return '<span class="badge st-warn">双语词典打分 · LEXICON</span>'
    return '<span class="badge st-muted">未记录打分模式</span>'


def _render_chart_panel(
    chart_id: str,
    title_zh: str,
    title_en: str,
    sample_count: int,
) -> str:
    default_range = "90D" if sample_count > 90 else "ALL"
    ranges = (
        ("30D", "30D"),
        ("90D", "90D"),
        ("ALL", "全部"),
    )
    range_html = "".join(
        f'<button type="button" class="range-btn" data-chart-range="{key}" '
        f'aria-pressed="{"true" if key == default_range else "false"}">{label}</button>'
        for key, label in ranges
    )
    return (
        f'<figure class="chart-panel" data-chart-panel="{_e(chart_id)}" tabindex="0">'
        '<div class="chart-header">'
        f'<div class="chart-title-wrap"><span class="chart-title-zh">{_e(title_zh)}</span>'
        f'<span class="chart-title-en">{_e(title_en)}</span></div>'
        f'<div class="range-group" role="group" aria-label="时间区间切换">{range_html}</div>'
        "</div>"
        f'<div class="chart-inspector" data-inspector-for="{_e(chart_id)}" role="region" aria-label="图表精确读数与步进">'
        '<div class="inspector-readout" data-inspector-readout aria-live="polite">'
        '<span class="inspector-x">加载中</span>'
        "</div>"
        '<div class="inspector-controls">'
        '<button type="button" class="inspector-btn" data-step="-1" aria-label="前一个交易日" title="前一个交易日（←）" disabled>◀</button>'
        '<button type="button" class="inspector-btn" data-step="1" aria-label="后一个交易日" title="后一个交易日（→）" disabled>▶</button>'
        '<button type="button" class="inspector-btn inspector-latest" data-step="latest" data-at-latest="true" aria-label="回到最新日期" disabled>最新</button>'
        "</div>"
        "</div>"
        f'<div id="{_e(chart_id)}" class="plot" data-chart-id="{_e(chart_id)}"></div>'
        "</figure>"
    )


def _render_alert_banner(alerts: list[Mapping[str, Any]]) -> str:
    if not alerts:
        return (
            '<div class="alert-banner is-calm">'
            '<span>双市场暂无极端情绪或背离警报 · 当前运行平稳</span>'
            '<span class="micro-tag is-accent">No Active Alerts</span>'
            "</div>"
        )
    has_danger = any(a.get("level") == "danger" for a in alerts)
    banner_cls = "alert-banner is-danger" if has_danger else "alert-banner is-active"
    items = []
    for alert in alerts:
        lvl = str(alert.get("level") or "warn")
        st_cls = "st-danger" if lvl == "danger" else "st-info" if lvl == "info" else "st-warn"
        mkt = _MARKET_LABEL.get(str(alert.get("market") or ""), str(alert.get("market") or ""))
        meaning = str(alert.get("meaning_zh") or alert.get("code") or "")
        code = str(alert.get("code") or "")
        items.append(
            f'<span class="alert-item {st_cls}">'
            f'<span class="alert-mkt">{_e(mkt)}</span>'
            f'<span>{_e(meaning)}</span>'
            f'<span class="code-pill">{_e(code)}</span>'
            "</span>"
        )
    return (
        f'<section class="{banner_cls}" aria-label="告警与背离速览">'
        f'<div class="alert-head"><span>告警与背离速览（{len(alerts)} 条）</span>'
        '<span class="module-en">Active Alerts &amp; Divergence Signals</span></div>'
        f'<div class="alert-list">{"".join(items)}</div>'
        "</section>"
    )


def _render_spread_strip(overview: Mapping[str, Any], markets: Mapping[str, Any]) -> str:
    spread = overview.get("score_spread_us_minus_cn")
    us_close = (markets.get("US") or {}).get("latest_close") or {}
    cn_close = (markets.get("CN") or {}).get("latest_close") or {}
    us_c = us_close.get("composite_score")
    cn_c = cn_close.get("composite_score")
    close_spread = (float(us_c) - float(cn_c)) if (_is_num(us_c) and _is_num(cn_c)) else None

    if _is_num(spread):
        sv = float(spread)
        val_html = f'<span class="spread-val">{sv:+.2f} 分</span>'
        if sv >= 8.0:
            note = f"美股合成总分高于 A 股 {sv:.2f} 分，海外风险偏好明显占优。"
        elif sv <= -8.0:
            note = f"A 股合成总分高于美股 {abs(sv):.2f} 分，境内情绪显著更热。"
        else:
            note = f"双市场情绪温差较小（{sv:+.2f} 分），跨市场风险偏好大体接近。"
    elif close_spread is not None:
        val_html = f'<span class="spread-val">最近收盘差 {close_spread:+.2f} 分</span>'
        note = (
            f"含周末休市会话，当日实时合成差暂停；按最近交易日收盘对比"
            f"（美股 {_e(us_close.get('trading_date'))} vs A 股 {_e(cn_close.get('trading_date'))}）。"
        )
    else:
        val_html = '<span class="spread-val">—</span>'
        note = "双市场尚缺可对比的合成总分样本。"

    return (
        '<div class="spread-strip">'
        '<div class="spread-main">'
        '<span class="spread-title">跨市场情绪差（US − CN）</span>'
        '<span class="spread-en">Cross-Market Sentiment Spread</span>'
        f"{val_html}"
        "</div>"
        f'<div class="spread-note">{note}</div>'
        "</div>"
    )


def _render_overview_market_card(market_key: str, mdata: Mapping[str, Any]) -> str:
    mk = market_key.lower()
    name_zh = str(mdata.get("name_zh") or market_key)
    name_en = str(mdata.get("name_en") or "")
    dot_cls = "dot-us" if market_key == "US" else "dot-cn"
    jump_label = "进入美股详览 →" if market_key == "US" else "进入 A 股详览 →"

    latest = mdata.get("latest")
    latest_close = mdata.get("latest_close")
    deltas = mdata.get("deltas") or {}

    if not latest:
        series_dates = (mdata.get("series") or {}).get("dates") or []
        empty_note = (
            f"已载入 {len(series_dates)} 个历史账本交易日，暂缺最新快照详情。"
            if series_dates
            else "当前市场尚未采集到情绪快照，等待定时任务运行。"
        )
        return (
            f'<article class="market-hero-card temp-none">'
            '<div class="market-hero-body">'
            '<div class="market-hero-top">'
            f'<div class="market-hero-title"><h3><span class="{dot_cls}"></span>{_e(name_zh)}</h3>'
            f'<div class="market-hero-en">{_e(name_en)}</div></div>'
            '<div class="market-hero-badges"><span class="badge">暂无数据</span></div>'
            "</div>"
            '<div class="hero-score-row"><div class="hero-score-primary"><span class="hero-score-val">—</span></div></div>'
            f'{_gauge_html(None, "temp-none")}'
            f'<div class="empty-box">{_e(empty_note)}</div>'
            '<div class="hero-card-actions">'
            '<span class="hero-meta-note">暂无最新冻结记录</span>'
            f'<button type="button" class="action-link-btn" data-go-tab="{mk}">{_e(jump_label)}</button>'
            "</div>"
            "</div>"
            f'{_explainer("融合社媒文本极性与客观盘面锚的 0–100 综合温度指标。", empty_note, "temp-none")}'
            "</article>"
        )

    is_weekend = latest.get("session") == "weekend"
    primary_score = latest.get("text_emotion_index") if is_weekend else latest.get("composite_score")
    band_label, band_cls = _temp_band(primary_score)
    day_label = _session_day_label(latest.get("trading_date"), latest.get("session"))

    # 日环比变化徽章（收盘态展示 composite_delta，周末态展示上一收盘的 composite_delta 参考）
    delta_val = deltas.get("composite_delta")
    prev_date = deltas.get("prev_date")
    if not is_weekend and _is_num(delta_val):
        dv = float(delta_val)
        if dv > 0.005:
            delta_html = f'<span class="delta-pill delta-up">▲ {dv:+.2f}</span>'
        elif dv < -0.005:
            delta_html = f'<span class="delta-pill delta-down">▼ {dv:+.2f}</span>'
        else:
            delta_html = '<span class="delta-pill delta-flat">0.00</span>'
    else:
        delta_html = ""

    badges = [f'<span class="micro-tag tabular">{_e(day_label)}</span>']
    if is_weekend:
        badges.append('<span class="micro-tag is-weekend">周末休市 · 无盘面锚</span>')
    badges.append(f'<span class="badge">{_e(band_label)}</span>')

    unit_text = "社交文本极性 · 周末读数" if is_weekend else "/ 100 合成总分"
    weekend_close_html = ""
    if is_weekend:
        if latest_close and _is_num(latest_close.get("composite_score")):
            lc_score = float(latest_close["composite_score"])
            lc_label, _ = _temp_band(lc_score)
            weekend_close_html = (
                '<div class="weekend-close-row">'
                f'<span>上一交易日收盘合成总分（{_e(latest_close.get("trading_date"))}）</span>'
                f'<strong>{lc_score:.2f} / 100 · {_e(lc_label)}</strong>'
                "</div>"
            )
        else:
            weekend_close_html = (
                '<div class="weekend-close-row">'
                "<span>上一交易日收盘合成总分</span><strong>暂无收盘记录</strong>"
                "</div>"
            )

    prev_note = f"环比基准：{prev_date}" if prev_date and not is_weekend else f"有效帖数：{_fmt_int(latest.get('post_count'))}"
    return (
        f'<article class="market-hero-card {band_cls}">'
        '<div class="market-hero-body">'
        '<div class="market-hero-top">'
        f'<div class="market-hero-title"><h3><span class="{dot_cls}"></span>{_e(name_zh)}</h3>'
        f'<div class="market-hero-en">{_e(name_en)}</div></div>'
        f'<div class="market-hero-badges">{"".join(badges)}</div>'
        "</div>"
        '<div class="hero-score-row">'
        f'<div class="hero-score-primary"><span class="hero-score-val">{_fmt_score(primary_score)}</span>'
        f'<span class="hero-score-unit">{_e(unit_text)}</span></div>'
        f"{delta_html}"
        "</div>"
        f"{weekend_close_html}"
        f"{_gauge_html(primary_score, band_cls)}"
        f'{_render_direction_bar(latest.get("direction_breakdown"), show_sample_badge=False)}'
        '<div class="micro-tracks">'
        f'<div class="micro-track-box"><div class="micro-track-label">文本极性 Text</div>'
        f'<div class="micro-track-val">{_fmt_score(latest.get("text_emotion_index"))}</div></div>'
        f'<div class="micro-track-box"><div class="micro-track-label">盘面锚 Anchor</div>'
        f'<div class="micro-track-val">{"休市" if is_weekend else _fmt_score(latest.get("anchor_score"))}</div></div>'
        f'<div class="micro-track-box"><div class="micro-track-label">20日声量 Z</div>'
        f'<div class="micro-track-val">{_fmt_signed(latest.get("volume_zscore_20d"), "σ")}</div></div>'
        "</div>"
        '<div class="hero-card-actions">'
        f'<span class="hero-meta-note">{_e(prev_note)}</span>'
        f'<button type="button" class="action-link-btn" data-go-tab="{mk}">{_e(jump_label)}</button>'
        "</div>"
        "</div>"
        f'{_explainer("大盘合成总分融合社交文本情绪与客观盘面锚，衡量整体市场情绪温度。", _explain_composite(latest), band_cls)}'
        "</article>"
    )


def _render_cross_sector_matrix(markets: Mapping[str, Any]) -> str:
    us_snap = (markets.get("US") or {}).get("latest_close") or (markets.get("US") or {}).get("latest") or {}
    cn_snap = (markets.get("CN") or {}).get("latest_close") or (markets.get("CN") or {}).get("latest") or {}
    us_sectors = us_snap.get("sectors") or {}
    cn_sectors = cn_snap.get("sectors") or {}

    rows = []
    for code in SECTOR_ORDER:
        us_s = us_sectors.get(code) or {}
        cn_s = cn_sectors.get(code) or {}
        us_comp = us_s.get("composite_score")
        cn_comp = cn_s.get("composite_score")
        us_lbl, us_cls = _temp_band(us_comp)
        cn_lbl, cn_cls = _temp_band(cn_comp)
        spread = (float(us_comp) - float(cn_comp)) if (_is_num(us_comp) and _is_num(cn_comp)) else None
        rows.append(
            "<tr>"
            + _td(
                "风格板块",
                f'<span class="td-title">{_e(SECTOR_NAMES[code])}</span>'
                f'<span class="td-sub">{_e(SECTOR_EN_NAMES[code])}</span>',
            )
            + _td(
                "美股合成",
                f'<span class="badge {us_cls}">{_fmt_score(us_comp)} · {_e(us_lbl)}</span>',
            )
            + _td(
                "美股文本 / 盘面",
                f'{_fmt_score(us_s.get("text_emotion_index"))} / {_fmt_score(us_s.get("anchor_score"))}',
                num=True,
            )
            + _td(
                "A 股合成",
                f'<span class="badge {cn_cls}">{_fmt_score(cn_comp)} · {_e(cn_lbl)}</span>',
            )
            + _td(
                "A 股文本 / 盘面",
                f'{_fmt_score(cn_s.get("text_emotion_index"))} / {_fmt_score(cn_s.get("anchor_score"))}',
                num=True,
            )
            + _td("温差 US−CN", _fmt_signed(spread, " 分"), num=True)
            + "</tr>"
        )
    return (
        '<section class="module">'
        '<div class="module-head"><div class="module-head-main">'
        '<div class="module-title-row"><h3>四大风格跨市场横向对比</h3>'
        '<span class="module-en">Cross-Market 4-Style Sentiment Matrix</span></div>'
        '<p class="module-subtitle">优先采用双方最近收盘快照对比各风格合成总分、文本极性与盘面锚读数。</p>'
        "</div></div>"
        '<div class="table-wrap"><table class="table">'
        '<thead><tr><th>风格板块</th><th>美股合成总分</th><th class="num">美股文本 / 盘面</th>'
        '<th>A 股合成总分</th><th class="num">A 股文本 / 盘面</th><th class="num">跨市场温差</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div>'
        "</section>"
    )


def _render_overview_tab(view_model: Mapping[str, Any]) -> str:
    overview = view_model.get("overview") or {}
    markets = view_model.get("markets") or {}
    us_dates = ((markets.get("US") or {}).get("series") or {}).get("dates") or []
    cn_dates = ((markets.get("CN") or {}).get("series") or {}).get("dates") or []
    union_count = len(set(us_dates) | set(cn_dates))

    return (
        '<div id="panel-overview" class="tab-panel is-active" role="tabpanel" aria-labelledby="tab-btn-overview">'
        f'{_render_alert_banner(list(overview.get("active_alerts") or ()))}'
        f'{_render_spread_strip(overview, markets)}'
        '<section class="grid-2" aria-label="双市场核心温度对比">'
        f'{_render_overview_market_card("US", markets.get("US") or {})}'
        f'{_render_overview_market_card("CN", markets.get("CN") or {})}'
        "</section>"
        '<section class="module" style="margin-top:16px">'
        '<div class="module-head"><div class="module-head-main">'
        '<div class="module-title-row"><h3>双市场大盘历史同图对比</h3>'
        '<span class="module-en">Dual-Market Broad Composite History</span></div>'
        '<p class="module-subtitle">按交易日并集对齐展示美股与 A 股收盘合成总分，缺失交易日自动断开不连线；点击画布任意处即可锁定日期。</p>'
        "</div></div>"
        f'{_render_chart_panel("chart-overview-compare", "美股 vs A 股合成总分走势", "US vs CN Composite Score (0–100)", union_count)}'
        "</section>"
        f"{_render_cross_sector_matrix(markets)}"
        "</div>"
    )


def _render_snapshot_core_cards(
    snap: Mapping[str, Any],
    mdata: Mapping[str, Any],
    *,
    is_latest_idx: bool,
) -> str:
    is_weekend = snap.get("session") == "weekend"
    comp = snap.get("composite_score")
    text = snap.get("text_emotion_index")
    anchor = snap.get("anchor_score")
    vol_z = snap.get("volume_zscore_20d")

    comp_label, comp_cls = ("周末休市", "st-info") if is_weekend else _temp_band(comp)
    text_label, text_cls = _temp_band(text)
    anchor_audit = snap.get("anchor_audit") or {}
    if is_weekend:
        anchor_label, anchor_cls = ("周末休市", "st-info")
    elif _is_num(anchor):
        anchor_label, anchor_cls = _temp_band(anchor)
    else:
        anchor_label, anchor_cls = _PLATFORM_STATUS_MAP.get(str(anchor_audit.get("status") or ""), ("暂不可用", "temp-none"))

    if not _is_num(vol_z):
        vol_label = "预热期" if snap.get("volume_flag") == "WARMUP" else "暂无"
        vol_cls = "st-muted"
    elif float(vol_z) >= 1.5:
        vol_label, vol_cls = ("显著放量", "temp-warm")
    elif float(vol_z) <= -1.0:
        vol_label, vol_cls = ("讨论冷清", "temp-cool")
    else:
        vol_label, vol_cls = ("声量平稳", "temp-neutral")

    latest_close = mdata.get("latest_close") or {}
    deltas = mdata.get("deltas") or {}
    if is_weekend and _is_num(latest_close.get("composite_score")):
        comp_fact = f'<span>上一收盘（{_e(latest_close.get("trading_date"))}）：{float(latest_close["composite_score"]):.2f} 分</span>'
    elif is_latest_idx and not is_weekend and _is_num(deltas.get("composite_delta")):
        comp_fact = f'<span>较前日（{_e(deltas.get("prev_date") or "")}）：{_fmt_signed(deltas["composite_delta"], " 分")}</span>'
    else:
        comp_fact = f'<span>日期：{_e(snap.get("trading_date"))}</span>'

    comp_val = "休市暂停" if is_weekend else _fmt_score(comp)
    comp_unit = "" if is_weekend or not _is_num(comp) else '<span class="kpi-unit">/ 100</span>'
    anchor_val = "休市暂停" if is_weekend else _fmt_score(anchor)
    anchor_unit = "" if is_weekend or not _is_num(anchor) else '<span class="kpi-unit">/ 100</span>'

    return (
        f'<article class="kpi-card {comp_cls}">'
        '<div class="kpi-card-body">'
        '<div class="kpi-head"><div class="kpi-titles"><h3>大盘合成总分</h3><div class="kpi-en">Composite Score</div></div>'
        f'<span class="badge">{_e(comp_label)}</span></div>'
        f'<div class="kpi-value">{comp_val}{comp_unit}</div>'
        f'{_gauge_html(None if is_weekend else comp, comp_cls)}'
        f'<div class="kpi-facts">{comp_fact}</div>'
        "</div>"
        f'{_explainer("融合社媒文本极性与客观盘面锚的 0–100 综合温度指标。", _explain_composite(snap), comp_cls)}'
        "</article>"
        f'<article class="kpi-card {text_cls}">'
        '<div class="kpi-card-body">'
        '<div class="kpi-head"><div class="kpi-titles"><h3>社交文本极性</h3><div class="kpi-en">Text Polarity</div></div>'
        f'<span class="badge">{_e(text_label)}</span></div>'
        f'<div class="kpi-value">{_fmt_score(text)}{"<span class=kpi-unit>/ 100</span>" if _is_num(text) else ""}</div>'
        f"{_gauge_html(text, text_cls)}"
        f'<div class="kpi-facts"><span>狂热帖 {_fmt_pct(snap.get("euphoria_ratio"))}</span>'
        f'<span>恐慌帖 {_fmt_pct(snap.get("panic_ratio"))}</span></div>'
        f'{_render_direction_bar(snap.get("direction_breakdown"), show_sample_badge=False)}'
        "</div>"
        f'{_explainer("各平台加权语义情绪分，直接反映市场参与者的主观冷热。", _explain_text_polarity(snap), text_cls)}'
        "</article>"
        f'<article class="kpi-card {anchor_cls}">'
        '<div class="kpi-card-body">'
        '<div class="kpi-head"><div class="kpi-titles"><h3>客观盘面锚</h3><div class="kpi-en">Market Anchor</div></div>'
        f'<span class="badge">{_e(anchor_label)}</span></div>'
        f'<div class="kpi-value">{anchor_val}{anchor_unit}</div>'
        f'{_gauge_html(None if is_weekend else anchor, anchor_cls)}'
        f'<div class="kpi-desc">{_e(snap.get("anchor_desc_zh") or "")}</div>'
        "</div>"
        f'{_explainer("基于指数涨跌、波动率与风格强弱的客观行情温度锚点。", _explain_anchor(snap), anchor_cls)}'
        "</article>"
        f'<article class="kpi-card {vol_cls}">'
        '<div class="kpi-card-body">'
        '<div class="kpi-head"><div class="kpi-titles"><h3>讨论声量偏离</h3><div class="kpi-en">Volume Z-Score 20D</div></div>'
        f'<span class="badge">{_e(vol_label)}</span></div>'
        f'<div class="kpi-value">{_fmt_signed(vol_z, "σ") if _is_num(vol_z) else "—"}</div>'
        f'<div class="kpi-facts"><span>有效帖 {_fmt_int(snap.get("post_count"))} 条</span>'
        f'<span>20 日基线 {_fmt_int(snap.get("volume_baseline_days"))} 天</span></div>'
        '<div class="kpi-desc">Z ≥ +1.5 为放量升温，Z ≤ -1.0 为讨论冰点。</div>'
        "</div>"
        f'{_explainer("当日有效帖数相对近 20 个交易日均值的标准差偏离度。", _explain_volume(snap), vol_cls)}'
        "</article>"
    )


def _render_sector_cards(snap: Mapping[str, Any]) -> str:
    is_weekend = snap.get("session") == "weekend"
    sectors = snap.get("sectors") or {}
    cards = []
    for code in SECTOR_ORDER:
        sec = sectors.get(code) or {}
        primary = sec.get("text_emotion_index") if is_weekend else sec.get("composite_score")
        band_label, band_cls = _temp_band(primary)
        div_badges = "".join(
            f'<span class="micro-tag {"is-danger" if f in DANGER_FLAGS else "is-warn"}">{_e(FLAG_NAMES.get(f, f))}</span>'
            for f in (sec.get("divergence_flags") or ())
        )
        top_items = [t for t in (sec.get("top_tickers") or ()) if isinstance(t, Mapping)][:5]
        if top_items:
            pill_parts = []
            for t in top_items:
                t_name = str(t.get("name") or t.get("symbol") or "").strip()
                t_ind = str(t.get("industry") or "").strip()
                t_cnt = t.get("post_count")
                tip_bits = [b for b in (t_ind, f"近5日 {int(t_cnt)} 帖" if _is_num(t_cnt) else "") if b]
                tip_attr = f' title="{_e(" · ".join(tip_bits))}"' if tip_bits else ""
                pill_parts.append(f'<span class="ticker-pill"{tip_attr}>{_e(t_name)}</span>')
            tickers_html = "".join(pill_parts)
        else:
            tickers_html = '<span class="sector-tickers-empty">近期热议样本累积中</span>'
        cards.append(
            f'<article class="sector-card {band_cls}">'
            '<div class="sector-body">'
            '<div class="sector-head">'
            f'<div class="sector-titles"><h3>{_e(sec.get("name_zh") or SECTOR_NAMES[code])}</h3>'
            f'<div class="sector-en">{_e(sec.get("name_en") or SECTOR_EN_NAMES[code])}</div></div>'
            f'<div class="sector-badges"><span class="badge">{_e(band_label)}</span>{div_badges}</div>'
            "</div>"
            '<div class="sector-score-line">'
            f'<div><span class="sector-score-num">{_fmt_score(primary)}</span>'
            f'<span class="kpi-unit">{"社交文本极性" if is_weekend else "/ 100 合成总分"}</span></div>'
            f'<span class="micro-tag">锚点：{_e(sec.get("anchor_zh") or "—")}</span>'
            "</div>"
            f"{_gauge_html(primary, band_cls)}"
            '<div class="sector-metrics">'
            f'<div class="sector-metric-cell"><div class="sector-metric-k">合成总分</div><div class="sector-metric-v">{"休市" if is_weekend else _fmt_score(sec.get("composite_score"))}</div></div>'
            f'<div class="sector-metric-cell"><div class="sector-metric-k">文本极性</div><div class="sector-metric-v">{_fmt_score(sec.get("text_emotion_index"))}</div></div>'
            f'<div class="sector-metric-cell"><div class="sector-metric-k">盘面锚</div><div class="sector-metric-v">{"休市" if is_weekend else _fmt_score(sec.get("anchor_score"))}</div></div>'
            f'<div class="sector-metric-cell"><div class="sector-metric-k">20日声量 Z</div><div class="sector-metric-v">{_fmt_signed(sec.get("volume_zscore_20d"), "σ") if _is_num(sec.get("volume_zscore_20d")) else "—"}</div></div>'
            f'<div class="sector-metric-cell"><div class="sector-metric-k">有效帖数</div><div class="sector-metric-v">{_fmt_int(sec.get("post_count"))}</div></div>'
            f'<div class="sector-metric-cell"><div class="sector-metric-k">狂热 / 恐慌</div><div class="sector-metric-v">{_fmt_pct(sec.get("euphoria_ratio"), 0)} / {_fmt_pct(sec.get("panic_ratio"), 0)}</div></div>'
            "</div>"
            f'{_render_direction_bar(sec.get("direction_breakdown"), show_sample_badge=True)}'
            f'<div class="sector-tickers"><span>近期热议标的：</span>{tickers_html}</div>'
            "</div>"
            f'{_explainer(f"覆盖：{sec.get("scope_zh") or "—"}。", _explain_sector(sec, is_weekend=is_weekend), band_cls)}'
            "</article>"
        )
    return "".join(cards)


def _render_platforms_block(market_key: str, snap: Mapping[str, Any]) -> str:
    rows = []
    for p in snap.get("platforms") or ():
        st_label, st_cls = _PLATFORM_STATUS_MAP.get(str(p.get("status") or ""), (str(p.get("status") or "未知"), "st-muted"))
        rows.append(
            "<tr>"
            + _td(
                "平台",
                f'<span class="td-title">{_e(p.get("name_zh") or p.get("platform"))}</span>'
                f'<span class="td-sub">{_e(p.get("desc_zh") or p.get("platform"))}</span>',
            )
            + _td("状态", f'<span class="badge {st_cls}">{_e(st_label)}</span>')
            + _td("有效权重", _fmt_pct(p.get("effective_weight")), num=True)
            + _td("解析帖数", _fmt_int(p.get("parsed_posts")), num=True)
            + _td("载入批次", _fmt_int(p.get("batches_loaded")), num=True)
            + _td("异常行数", _fmt_int(p.get("invalid_rows")), num=True)
            + "</tr>"
        )
    tbody = "".join(rows) or '<tr><td colspan="6" class="empty-row">当前快照暂无平台采集明细。</td></tr>'
    anchor_audit = snap.get("anchor_audit") or {}
    sym_map = ANCHOR_SYMBOL_NAMES.get(market_key, {})
    obs_pills = "".join(
        f'<span class="ticker-pill">{_e(sym_map.get(sym, sym))}</span>'
        for sym in (anchor_audit.get("eligible_observations") or ())
    ) or '<span class="td-sub">无有效观测标的</span>'
    vix_src = anchor_audit.get("vix_source")
    vix_html = f'<span>VIX 来源：<strong>{_e(str(vix_src).upper())}</strong></span>' if market_key == "US" and vix_src else ""
    cal_items = []
    for code, cal in (snap.get("platform_calibrations") or {}).items():
        if not isinstance(cal, Mapping):
            continue
        plat_name = PLATFORM_META.get(code, (code, ""))[0]
        status = cal.get("status")
        win = _fmt_int(cal.get("window_days"))
        raw_p = f"{float(cal['raw_polarity']):+.3f}" if _is_num(cal.get("raw_polarity")) else "—"
        if status == "CALIBRATED":
            cal_p = f"{float(cal['calibrated_polarity']):+.3f}" if _is_num(cal.get("calibrated_polarity")) else "—"
            off = _fmt_signed(cal.get("offset_points"), " 分")
            cal_items.append(
                f'<span class="micro-tag is-accent">{_e(plat_name)} 20日 PIT 校零：已校零（基线 {win} 日，偏移 {off}，原始 {raw_p} → 校零 {cal_p}）</span>'
            )
        elif status == "WARMUP_EXCLUDED":
            cal_items.append(
                f'<span class="micro-tag is-warn">{_e(plat_name)} 20日 PIT 校零：冷启动剔除（基线 {win}/5 日，原始 {raw_p}）</span>'
            )
    cal_strip = (
        f'<div class="anchor-inline-strip"><div><strong>平台校零审计：</strong>'
        f'<span class="pill-list" style="display:inline-flex;margin-left:6px">{"".join(cal_items)}</span></div></div>'
        if cal_items else ""
    )
    return (
        '<div class="table-wrap"><table class="table">'
        '<thead><tr><th>来源平台</th><th>校验状态</th><th class="num">有效权重</th>'
        '<th class="num">解析帖数</th><th class="num">载入批次</th><th class="num">异常行数</th></tr></thead>'
        f"<tbody>{tbody}</tbody></table></div>"
        f"{cal_strip}"
        '<div class="anchor-inline-strip">'
        f'<div><strong>盘面锚有效观测：</strong><span class="pill-list" style="display:inline-flex;margin-left:6px">{obs_pills}</span></div>'
        f'<div>{vix_html} <span>载入批次：<strong>{_fmt_int(anchor_audit.get("batches_loaded"))}</strong></span></div>'
        "</div>"
    )


def _render_apewisdom_block(snap: Mapping[str, Any]) -> str:
    rows = []
    for item in snap.get("apewisdom_top") or ():
        rank = item.get("rank")
        rank_24 = item.get("rank_24h_ago")
        rank_note = ""
        if _is_num(rank) and _is_num(rank_24):
            diff = int(rank_24) - int(rank)
            if diff > 0:
                rank_note = f'<span class="td-sub">▲ +{diff} (24h)</span>'
            elif diff < 0:
                rank_note = f'<span class="td-sub">▼ {diff} (24h)</span>'
        sec_code = item.get("sector")
        chg = item.get("mentions_change_24h")
        chg_html = f'<span class="td-sub">{_fmt_signed(float(chg) * 100.0, "%")}</span>' if _is_num(chg) else ""
        name_zh = item.get("name_zh")
        name_en = item.get("name") or item.get("ticker")
        sub_name = f"{name_zh} · {name_en}" if name_zh else str(name_en)
        rows.append(
            "<tr>"
            + _td("排名", f'<span class="td-title">#{_fmt_int(rank)}</span>{rank_note}', num=True)
            + _td("标的", f'<span class="td-title">{_e(item.get("ticker"))}</span><span class="td-sub">{_e(sub_name)}</span>')
            + _td("风格归属", _sector_tag_html(sec_code))
            + _td("提及次数", f'<span class="td-title">{_fmt_int(item.get("mentions"))}</span>{chg_html}', num=True)
            + _td("点赞数", _fmt_int(item.get("upvotes")), num=True)
            + "</tr>"
        )
    tbody = "".join(rows) or '<tr><td colspan="5" class="empty-row">当前快照暂无 ApeWisdom Reddit 热议榜单数据。</td></tr>'
    return (
        '<div class="table-wrap"><table class="table">'
        '<thead><tr><th class="num">排名</th><th>标的代码与名称</th><th>风格归属</th>'
        '<th class="num">24h 提及</th><th class="num">点赞数</th></tr></thead>'
        f"<tbody>{tbody}</tbody></table></div>"
    )


def _consensus_name_html(item: Mapping[str, Any]) -> str:
    code = str(item.get("display_code") or item.get("ticker") or "").strip()
    name = str(item.get("name") or "").strip()
    parts = []
    if name and name != code:
        parts.append(f'<span class="consensus-name">{_e(name)}</span><span class="consensus-code tabular">{_e(code)}</span>')
    else:
        parts.append(f'<span class="consensus-name tabular">{_e(code or name)}</span>')
    industry = str(item.get("industry") or "").strip()
    if industry:
        parts.append(f'<span class="industry-badge">{_e(industry)}</span>')
    dt_info = format_dragon_tiger_display(item.get("dragon_tiger"))
    if dt_info is not None:
        parts.append(
            f'<span class="dt-badge is-{_e(dt_info["badge_tone"])}" '
            f'title="{_e(dt_info["tooltip_text"])}">{_e(dt_info["badge_text"])}</span>'
        )
    return "".join(parts)


def _consensus_dt_meta_html(item: Mapping[str, Any]) -> str:
    dt_info = format_dragon_tiger_display(item.get("dragon_tiger"))
    if dt_info is None or not dt_info["detail_text"]:
        return ""
    return f'<div class="consensus-dt-meta tabular">{_e(dt_info["detail_text"])}</div>'


def _consensus_ratio_text(item: Mapping[str, Any], side: str) -> str:
    display = item.get("ratio_display")
    if isinstance(display, str) and display.strip():
        return display.strip()
    ratio = item.get("bull_ratio" if side == "bull" else "bear_ratio")
    if not _is_num(ratio):
        return "—"
    rv = float(ratio)
    return "> 95%" if rv > 0.95 else f"{round(rv * 100)}%"


def _render_consensus_row(item: Mapping[str, Any], rank: int, side: str) -> str:
    rank_cls = "consensus-rank is-top" if rank <= 3 else "consensus-rank"
    reason = str(item.get("reason") or "").strip()
    dt_meta_html = _consensus_dt_meta_html(item)
    reason_html = f'<div class="consensus-reason">{_e(reason)}</div>' if reason else ""
    ratio_text = _consensus_ratio_text(item, side)
    n_count = _fmt_int(item.get("directional_count"))
    return (
        f'<li class="consensus-item is-{side}">'
        '<div class="consensus-item-top">'
        '<div class="consensus-item-left">'
        f'<span class="{rank_cls} tabular">{rank}</span>'
        f'<div class="consensus-name-wrap">{_consensus_name_html(item)}</div>'
        "</div>"
        '<div class="consensus-stat">'
        f'<span class="consensus-ratio tabular">{_e(ratio_text)}</span>'
        f'<span class="consensus-n tabular">{n_count} 帖</span>'
        "</div>"
        "</div>"
        f"{dt_meta_html}"
        f"{reason_html}"
        "</li>"
    )


def _render_contested_row(item: Mapping[str, Any]) -> str:
    bull_pct = float(item["bull_pct"]) if _is_num(item.get("bull_pct")) else 50.0
    bear_pct = float(item["bear_pct"]) if _is_num(item.get("bear_pct")) else max(0.0, 100.0 - bull_pct)
    total = bull_pct + bear_pct
    wb = (bull_pct / total * 100.0) if total > 0.0 else 50.0
    ws = max(0.0, 100.0 - wb)
    dt_meta_html = _consensus_dt_meta_html(item)
    return (
        '<li class="contested-item">'
        f'<div class="consensus-contested-head"><div class="consensus-name-wrap">{_consensus_name_html(item)}</div>{dt_meta_html}</div>'
        '<div class="contested-right">'
        f'<span class="contested-readout tabular"><span class="is-bull">{round(bull_pct)}% 多</span> / <span class="is-bear">{round(bear_pct)}% 空</span></span>'
        f'<div class="contested-bar">'
        f'<span class="contested-seg is-bull" style="width:{wb:.1f}%"></span>'
        f'<span class="contested-seg is-bear" style="width:{ws:.1f}%"></span>'
        "</div>"
        "</div>"
        "</li>"
    )


def _render_consensus_block(snap: Mapping[str, Any]) -> str:
    footnote = (
        '<p class="consensus-footnote">'
        "基于全市场社区观点与动态热股通道统计（独立于主情绪指数），按统计置信度排序，避免小样本虚高；占比仅反映社区样本共识，不构成投资建议。"
        "</p>"
    )
    raw = snap.get("bull_bear_consensus")
    if not isinstance(raw, Mapping):
        return (
            '<div class="consensus-empty">'
            '<div class="consensus-empty-title">本期暂无达标多空共识标的（样本积累中）</div>'
            '<div class="consensus-empty-sub">该历史快照未包含近 5 日多空共识统计。</div>'
            "</div>"
            f"{footnote}"
        )

    bull_top = list(raw.get("bullish_top") or ())[:10]
    bear_top = list(raw.get("bearish_top") or ())[:10]
    contested_top = list(raw.get("contested_top") or ())[:5]
    threshold_pct = round(float(raw.get("consensus_threshold") or 0.60) * 100)
    min_posts = int(raw.get("min_directional_posts") or 15)
    win_days = int(raw.get("window_trading_days") or 0)
    win_start = raw.get("window_start")
    win_end = raw.get("window_end")
    bull_qual = int(raw.get("bullish_qualified_count") or len(bull_top))
    bear_qual = int(raw.get("bearish_qualified_count") or len(bear_top))

    if win_start and win_end:
        day_suffix = f"（{win_days} 个交易日）" if 0 < win_days < 5 else ""
        range_label = f"{win_start} — {win_end}{day_suffix}"
    elif win_days > 0:
        range_label = f"近 {win_days} 个交易日"
    else:
        range_label = "滚动观察窗积累中"

    meta_bar = (
        '<div class="consensus-meta">'
        f'<span class="micro-tag is-accent tabular">{_e(range_label)}</span>'
        f'<span class="micro-tag tabular">共识阈值 ≥ {threshold_pct}%</span>'
        f'<span class="micro-tag tabular">观点门槛 ≥ {min_posts} 帖</span>'
        "</div>"
    )
    transparency = (
        '<div class="consensus-transparency tabular">'
        f'近 5 日抽样有效帖 <strong>{_fmt_zh_count(raw.get("sampled_posts"))}</strong> 篇 · '
        f'入模打分 <strong>{_fmt_zh_count(raw.get("scored_posts"))}</strong> 篇 · '
        f'有效多空观点 <strong>{_fmt_zh_count(raw.get("directional_posts"))}</strong> 篇'
        "</div>"
    )

    if not bull_top and not bear_top and not contested_top:
        return (
            f"{meta_bar}"
            '<div class="consensus-empty">'
            '<div class="consensus-empty-title">本期暂无达标多空共识标的（样本积累中）</div>'
            f'<div class="consensus-empty-sub">当前滚动窗口内尚无有效多空观点 ≥ {min_posts} 帖的标的。</div>'
            "</div>"
            f"{transparency}"
            f"{footnote}"
        )

    bull_badge = "TOP 10" if bull_qual > 10 else f"{bull_qual} 只达标"
    bull_body = (
        f'<ol class="consensus-list">{"".join(_render_consensus_row(item, i + 1, "bull") for i, item in enumerate(bull_top))}</ol>'
        if bull_top
        else f'<div class="consensus-col-empty">本期无 ≥{threshold_pct}% 集中看多标的</div>'
    )
    bear_body = (
        f'<ol class="consensus-list">{"".join(_render_consensus_row(item, i + 1, "bear") for i, item in enumerate(bear_top))}</ol>'
        if bear_top
        else f'<div class="consensus-col-empty">本期无 ≥{threshold_pct}% 集中看空标的</div>'
    )
    contested_list_cls = "contested-list is-single" if len(contested_top) == 1 else "contested-list"
    if contested_top:
        contested_section = (
            '<div class="consensus-col consensus-col-contested">'
            '<div class="consensus-col-head">'
            '<div class="consensus-col-title"><span class="consensus-dot is-contested"></span><span>热度高、分歧大</span><span class="consensus-col-en">High-Buzz Contested</span></div>'
            '<span class="consensus-count-pill is-contested">候选关注</span>'
            "</div>"
            f'<ul class="{contested_list_cls}">{"".join(_render_contested_row(item) for item in contested_top)}</ul>'
            "</div>"
        )
    else:
        contested_section = (
            '<div class="consensus-col consensus-col-contested is-empty">'
            '<div class="consensus-col-head">'
            '<div class="consensus-col-title"><span class="consensus-dot is-contested"></span><span>热度高、分歧大</span><span class="consensus-col-en">High-Buzz Contested</span></div>'
            "</div>"
            '<span class="consensus-contested-empty-text">本期无高热度显著分歧标的</span>'
            "</div>"
        )

    return (
        f"{meta_bar}"
        '<div class="consensus-grid">'
        '<div class="consensus-col consensus-col-bull">'
        '<div class="consensus-col-head">'
        '<div class="consensus-col-title"><span class="consensus-dot is-bull"></span><span>集中看多</span><span class="consensus-col-en">Bullish Consensus</span></div>'
        f'<span class="consensus-count-pill is-bull tabular">{_e(bull_badge)}</span>'
        "</div>"
        f"{bull_body}"
        "</div>"
        '<div class="consensus-col consensus-col-bear">'
        '<div class="consensus-col-head">'
        '<div class="consensus-col-title"><span class="consensus-dot is-bear"></span><span>集中看空</span><span class="consensus-col-en">Bearish Consensus</span></div>'
        f'<span class="consensus-count-pill is-bear tabular">{bear_qual} 只达标</span>'
        "</div>"
        f"{bear_body}"
        "</div>"
        "</div>"
        f"{contested_section}"
        f"{transparency}"
        f"{footnote}"
    )


def _render_market_tab(market_key: str, mdata: Mapping[str, Any]) -> str:
    mk = market_key.lower()
    name_zh = str(mdata.get("name_zh") or market_key)
    name_en = str(mdata.get("name_en") or "")
    snapshots = list(mdata.get("snapshots") or ())
    series_dates = (mdata.get("series") or {}).get("dates") or []
    sample_count = len(series_dates)
    snap = snapshots[0] if snapshots else mdata.get("latest")

    if not snap:
        # 即使无最新快照，若账本有历史序列依然保留走势图区
        charts_html = ""
        if sample_count:
            charts_html = (
                '<div class="charts-stack">'
                + _render_chart_panel(f"chart-{mk}-tracks", "大盘三轨历史走势", "Broad Market 3-Track History", sample_count)
                + _render_chart_panel(f"chart-{mk}-volume", "讨论声量 Z-Score 与极端情绪结构", "Volume Z-Score & Extremes", sample_count)
                + _render_chart_panel(f"chart-{mk}-sectors", "四大风格板块历史轮动", "4-Style Sector Rotation", sample_count)
                + "</div>"
            )
        return (
            f'<div id="panel-{mk}" class="tab-panel" role="tabpanel" aria-labelledby="tab-btn-{mk}">'
            '<section class="module">'
            '<div class="module-head"><div class="module-head-main">'
            f'<div class="module-title-row"><h2>{_e(name_zh)}深度看板</h2><span class="module-en">{_e(name_en)}</span></div>'
            "</div></div>"
            '<div class="empty-box">当前市场暂无冻结的日度或周末快照数据，等待定时采集与报告任务生成。</div>'
            "</section>"
            f"{charts_html}"
            "</div>"
        )

    is_weekend = snap.get("session") == "weekend"
    options = "".join(
        f'<option value="{idx}">{_e(_session_day_label(s.get("trading_date"), s.get("session")))}</option>'
        for idx, s in enumerate(snapshots)
    )
    prev_disabled = " disabled" if len(snapshots) <= 1 else ""
    session_badge = (
        '<span class="micro-tag is-weekend">周末休市 · 无盘面锚</span>'
        if is_weekend
        else '<span class="micro-tag is-accent">交易日收盘快照</span>'
    )

    all_flags = list(
        dict.fromkeys(
            (
                *(snap.get("status_flags") or ()),
                *(snap.get("divergence_flags") or ()),
                *(
                    f
                    for code in SECTOR_ORDER
                    for f in (((snap.get("sectors") or {}).get(code) or {}).get("divergence_flags") or ())
                ),
            )
        )
    )
    flags_html = ""
    if all_flags:
        pills = []
        for code in all_flags:
            cls = "is-danger" if code in DANGER_FLAGS else "is-accent" if code in INFO_FLAGS else "is-warn"
            pills.append(
                f'<span class="micro-tag {cls}">{_e(FLAG_NAMES.get(code, code))} '
                f'<span class="code-pill">{_e(code)}</span></span>'
            )
        flags_html = f'<div class="flag-row">{"".join(pills)}</div>'

    bullets_html = "".join(f"<span>{_e(t)}</span>" for t in (snap.get("takeaways") or ())) or "<span>暂无当日文字要点。</span>"
    latest_close = mdata.get("latest_close") or {}
    close_hint = (
        f' · 上一交易日收盘（{_e(latest_close.get("trading_date"))}）合成总分 {float(latest_close["composite_score"]):.2f}'
        if is_weekend and _is_num(latest_close.get("composite_score"))
        else ""
    )

    apewisdom_section = ""
    if market_key == "US":
        apewisdom_section = (
            '<section class="module" style="margin-top:16px">'
            '<div class="module-head"><div class="module-head-main">'
            '<div class="module-title-row"><h3>美股 Reddit 热议 Top 15 榜单</h3>'
            '<span class="module-en">ApeWisdom Social Buzz Ranking</span></div>'
            '<p class="module-subtitle">追踪 Reddit 核心美股社区过去 24 小时提及热度与点赞排名。</p>'
            "</div></div>"
            f'<div id="apewisdom-wrap-us">{_render_apewisdom_block(snap)}</div>'
            "</section>"
        )

    picker_html = ""
    if snapshots:
        picker_html = (
            '<div class="snapshot-picker" aria-label="历史快照日期切换">'
            f'<label class="snapshot-picker-label" for="select-snapshot-{mk}">历史快照</label>'
            f'<select id="select-snapshot-{mk}" class="snapshot-select" data-snapshot-select="{market_key}">{options}</select>'
            f'<button type="button" class="picker-btn" data-snap-nav="{market_key}" data-dir="prev"{prev_disabled}>◀ 前一期</button>'
            f'<button type="button" class="picker-btn" data-snap-nav="{market_key}" data-dir="next" disabled>后一期 ▶</button>'
            f'<button type="button" class="picker-btn is-latest" data-snap-nav="{market_key}" data-dir="latest" disabled>最新</button>'
            "</div>"
        )

    return (
        f'<div id="panel-{mk}" class="tab-panel" role="tabpanel" aria-labelledby="tab-btn-{mk}">'
        '<div class="market-toolbar">'
        '<div class="market-toolbar-left">'
        f'<div class="market-toolbar-title"><h2>{_e(name_zh)}深度看板</h2><span class="module-en">{_e(name_en)}</span></div>'
        f'<div id="toolbar-badges-{mk}" class="market-toolbar-badges">'
        f'<span class="micro-tag tabular">{_e(snap.get("trading_date"))}</span>'
        f"{session_badge}{_scoring_mode_badge(snap.get('scoring_mode'))}"
        "</div>"
        "</div>"
        f"{picker_html}"
        "</div>"
        f'<section id="takeaway-strip-{mk}" class="takeaway-strip" aria-label="当日要点与告警">'
        '<div class="takeaway-meta">'
        f'<span>观察截止：<strong>{_e(_fmt_beijing_time(snap.get("cutoff_at")))}</strong>{close_hint}</span>'
        f'<span>有效帖数 <strong>{_fmt_int(snap.get("post_count"))}</strong> · 入模打分 <strong>{_fmt_int(snap.get("scored_post_count"))}</strong></span>'
        "</div>"
        f'<div class="takeaway-bullets">{bullets_html}</div>'
        f"{flags_html}"
        "</section>"
        f'<section id="core-cards-{mk}" class="grid-4" aria-label="核心三轨指标">'
        f"{_render_snapshot_core_cards(snap, mdata, is_latest_idx=True)}"
        "</section>"
        '<div class="charts-stack">'
        f'{_render_chart_panel(f"chart-{mk}-tracks", "大盘三轨历史走势", "Broad Market 3-Track History", sample_count)}'
        f'{_render_chart_panel(f"chart-{mk}-volume", "讨论声量 Z-Score 与极端情绪结构", "Volume Z-Score & Extremes", sample_count)}'
        f'{_render_chart_panel(f"chart-{mk}-sectors", "四大风格板块历史轮动", "4-Style Sector Rotation", sample_count)}'
        "</div>"
        '<section class="module" style="margin-top:16px">'
        '<div class="module-head"><div class="module-head-main">'
        '<div class="module-title-row"><h3>四大风格板块情绪卡片</h3>'
        '<span class="module-en">4-Style Sector Breakdown</span></div>'
        '<p class="module-subtitle">分板块追踪社媒主观情绪、客观盘面锚与风格背离信号。</p>'
        "</div></div>"
        f'<div id="sectors-grid-{mk}" class="grid-2">{_render_sector_cards(snap)}</div>'
        "</section>"
        '<section class="module consensus-module" style="margin-top:16px" aria-label="近 5 日情绪多空共识榜">'
        '<div class="module-head"><div class="module-head-main">'
        '<div class="module-title-row"><h3>近 5 日情绪多空共识榜</h3>'
        '<span class="module-en">5-Day Bull / Bear Consensus</span></div>'
        '<p class="module-subtitle">聚合滚动 5 个交易日跨通道有效观点，识别社区高度共识与显著分歧标的。</p>'
        "</div></div>"
        f'<div id="consensus-wrap-{mk}">{_render_consensus_block(snap)}</div>'
        "</section>"
        f"{apewisdom_section}"
        '<section class="module" style="margin-top:16px">'
        '<div class="module-head"><div class="module-head-main">'
        '<div class="module-title-row"><h3>来源平台权重与采集明细</h3>'
        '<span class="module-en">Platform Weights &amp; Capture Audit</span></div>'
        '<p class="module-subtitle">公开平台快照校验状态、动态重归一化权重与盘面锚有效观测标的。</p>'
        "</div></div>"
        f'<div id="platforms-wrap-{mk}">{_render_platforms_block(market_key, snap)}</div>'
        "</section>"
        "</div>"
    )


def _render_health_tab(view_model: Mapping[str, Any]) -> str:
    overview = view_model.get("overview") or {}
    health = overview.get("health") or {}
    markets = view_model.get("markets") or {}

    audit_cards = []
    platform_rows = []
    for market_key in ("US", "CN"):
        mdata = markets.get(market_key) or {}
        latest = mdata.get("latest")
        mkt_label = _MARKET_LABEL[market_key]
        sym_map = ANCHOR_SYMBOL_NAMES.get(market_key, {})

        if not latest:
            audit_cards.append(
                '<article class="audit-card">'
                f'<div class="audit-head"><h3>{_e(mdata.get("name_zh") or mkt_label)}运行审计</h3>'
                '<span class="badge st-muted">暂无快照</span></div>'
                '<div class="empty-box">该市场尚无最新冻结快照，等待数据采集完成。</div>'
                "</article>"
            )
            continue

        anchor_audit = latest.get("anchor_audit") or {}
        latest_close = mdata.get("latest_close") or {}
        close_anchor_audit = latest_close.get("anchor_audit") or {}
        use_close_obs = (
            latest.get("session") == "weekend"
            and not anchor_audit.get("eligible_observations")
            and bool(close_anchor_audit.get("eligible_observations"))
        )
        obs_source = close_anchor_audit if use_close_obs else anchor_audit
        obs_title = (
            f'盘面锚有效观测标的（最近收盘 {_e(latest_close.get("trading_date"))}）'
            if use_close_obs
            else "盘面锚有效观测标的"
        )
        a_status = str(anchor_audit.get("status") or "")
        a_lbl, a_cls = _PLATFORM_STATUS_MAP.get(a_status, (a_status or "未知", "st-muted"))
        obs_pills = "".join(
            f'<span class="ticker-pill">{_e(sym_map.get(sym, sym))}</span>'
            for sym in (obs_source.get("eligible_observations") or ())
        ) or '<span class="td-sub">暂无观测标的</span>'
        vix_src = anchor_audit.get("vix_source") or close_anchor_audit.get("vix_source")
        vix_item = (
            f'<div class="audit-kv-item"><span class="audit-k">VIX 数据来源</span>'
            f'<span class="audit-v">{_e(str(vix_src).upper()) if vix_src else "—"}</span></div>'
            if market_key == "US"
            else '<div class="audit-kv-item"><span class="audit-k">有效入池帖数</span>'
            f'<span class="audit-v">{_fmt_int(latest.get("post_count"))} 条</span></div>'
        )
        s_flags = latest.get("status_flags") or ()
        flag_pills = "".join(
            f'<span class="micro-tag {"is-danger" if f in DANGER_FLAGS else "is-accent" if f in INFO_FLAGS else "is-warn"}">'
            f'{_e(FLAG_NAMES.get(f, f))} <span class="code-pill">{_e(f)}</span></span>'
            for f in s_flags
        ) or '<span class="micro-tag is-accent">无运行异常标志</span>'

        audit_cards.append(
            '<article class="audit-card">'
            f'<div class="audit-head"><h3>{_e(mdata.get("name_zh") or mkt_label)}运行与打分审计</h3>'
            f'{_scoring_mode_badge(latest.get("scoring_mode"))}</div>'
            '<div class="audit-kv">'
            f'<div class="audit-kv-item"><span class="audit-k">最新快照日期</span>'
            f'<span class="audit-v">{_e(_session_day_label(latest.get("trading_date"), latest.get("session")))}</span></div>'
            f'<div class="audit-kv-item"><span class="audit-k">最新冻结截止时间</span>'
            f'<span class="audit-v">{_e(_fmt_beijing_time(latest.get("cutoff_at")))}</span></div>'
            f'<div class="audit-kv-item"><span class="audit-k">盘面锚校验状态</span>'
            f'<span class="audit-v"><span class="badge {a_cls}">{_e(a_lbl)}</span></span></div>'
            f"{vix_item}"
            "</div>"
            f'<div><div class="audit-k" style="margin-bottom:5px">{obs_title}</div><div class="pill-list">{obs_pills}</div></div>'
            f'<div><div class="audit-k" style="margin-bottom:5px">状态审计标志</div><div class="pill-list">{flag_pills}</div></div>'
            "</article>"
        )

        for p in latest.get("platforms") or ():
            st_lbl, st_cls = _PLATFORM_STATUS_MAP.get(str(p.get("status") or ""), (str(p.get("status") or "未知"), "st-muted"))
            platform_rows.append(
                "<tr>"
                + _td("市场", f'<span class="micro-tag">{_e(mkt_label)}</span>')
                + _td(
                    "来源平台",
                    f'<span class="td-title">{_e(p.get("name_zh") or p.get("platform"))}</span>'
                    f'<span class="td-sub">{_e(p.get("desc_zh") or p.get("platform"))}</span>',
                )
                + _td("状态", f'<span class="badge {st_cls}">{_e(st_lbl)}</span>')
                + _td("有效权重", _fmt_pct(p.get("effective_weight")), num=True)
                + _td("解析帖数", _fmt_int(p.get("parsed_posts")), num=True)
                + _td("载入批次", _fmt_int(p.get("batches_loaded")), num=True)
                + _td("异常行数", _fmt_int(p.get("invalid_rows")), num=True)
                + "</tr>"
            )

    plat_tbody = "".join(platform_rows) or '<tr><td colspan="7" class="empty-row">双市场暂未采集到平台状态记录。</td></tr>'

    return (
        '<div id="panel-health" class="tab-panel" role="tabpanel" aria-labelledby="tab-btn-health">'
        '<section class="health-stats" aria-label="全局平台健康计数">'
        f'<div class="health-stat st-ok"><div class="health-stat-label">已校验平台</div>'
        f'<div class="health-stat-en">Verified Platforms</div>'
        f'<div class="health-stat-val">{_fmt_int(health.get("verified", 0))} / {_fmt_int(health.get("total_platforms", 0))}</div></div>'
        f'<div class="health-stat st-muted"><div class="health-stat-label">未提供 / 缺失</div>'
        f'<div class="health-stat-en">Missing Snapshots</div>'
        f'<div class="health-stat-val">{_fmt_int(health.get("missing", 0))}</div></div>'
        f'<div class="health-stat st-warn"><div class="health-stat-label">警告 / 迟到</div>'
        f'<div class="health-stat-en">Late / Warning</div>'
        f'<div class="health-stat-val">{_fmt_int(health.get("warn", 0))}</div></div>'
        f'<div class="health-stat st-danger"><div class="health-stat-label">异常 / 解析失败</div>'
        f'<div class="health-stat-en">Invalid / Error</div>'
        f'<div class="health-stat-val">{_fmt_int(health.get("danger", 0))}</div></div>'
        "</section>"
        '<section class="module">'
        '<div class="module-head"><div class="module-head-main">'
        '<div class="module-title-row"><h2>双市场引擎与盘面锚健康审计</h2>'
        '<span class="module-en">Scoring Engine &amp; Market Anchor Audit</span></div>'
        '<p class="module-subtitle">监控 DeepSeek 语义打分运行态、盘面锚观测覆盖率与防未来函数截止时刻。</p>'
        "</div></div>"
        f'<div class="grid-2">{"".join(audit_cards)}</div>'
        "</section>"
        '<section class="module" style="margin-top:16px">'
        '<div class="module-head"><div class="module-head-main">'
        '<div class="module-title-row"><h3>双市场来源平台状态明细</h3>'
        '<span class="module-en">US &amp; CN Platform Status Detail</span></div>'
        '<p class="module-subtitle">汇总美股与 A 股最新快照的平台校验结果、权重与异常行数。</p>'
        "</div></div>"
        '<div class="table-wrap"><table class="table">'
        '<thead><tr><th>市场</th><th>来源平台</th><th>校验状态</th><th class="num">有效权重</th>'
        '<th class="num">解析帖数</th><th class="num">载入批次</th><th class="num">异常行数</th></tr></thead>'
        f"<tbody>{plat_tbody}</tbody></table></div>"
        "</section>"
        "</div>"
    )


def render_site_html(view_model: dict) -> str:
    """Render the self-contained light-theme dual-market interactive dashboard HTML."""
    data = json.dumps(view_model, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("</", "<\\/")
    markets = view_model.get("markets") or {}
    us_latest = (markets.get("US") or {}).get("latest") or {}
    cn_latest = (markets.get("CN") or {}).get("latest") or {}
    us_pill = _session_day_label(us_latest.get("trading_date"), us_latest.get("session"))
    cn_pill = _session_day_label(cn_latest.get("trading_date"), cn_latest.get("session"))
    gen_bj = _fmt_beijing_time(view_model.get("generated_at_beijing") or view_model.get("generated_at_utc"))

    return (
        "<!doctype html>\n"
        '<html lang="zh-CN">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="robots" content="noindex,nofollow">\n'
        f'<link rel="icon" type="image/svg+xml" href="{FAVICON_DATA_URI}">\n'
        "<title>双市场情绪指数看板 · Dual-Market Emotion Index</title>\n"
        f"<style>{SITE_CSS}</style>\n"
        f'<script src="{PLOTLY_CDN_URL}" defer></script>\n'
        "</head>\n"
        "<body>\n"
        '<header class="site-header">\n'
        '<div class="wrap header-inner">\n'
        '<div class="brand">'
        '<span class="brand-mark"></span>'
        '<div class="brand-text">'
        '<span class="brand-title">双市场情绪指数看板</span>'
        '<span class="brand-sub">Dual-Market Emotion Index · US &amp; CN</span>'
        "</div>"
        "</div>\n"
        '<nav class="tab-nav" role="tablist" aria-label="看板视图切换">'
        '<button type="button" id="tab-btn-overview" class="tab-btn is-active" role="tab" aria-selected="true" aria-controls="panel-overview" data-tab-target="overview">双市场总览 <span class="tab-en">Overview</span></button>'
        '<button type="button" id="tab-btn-us" class="tab-btn" role="tab" aria-selected="false" aria-controls="panel-us" data-tab-target="us">美股市场 <span class="tab-en">US Market</span></button>'
        '<button type="button" id="tab-btn-cn" class="tab-btn" role="tab" aria-selected="false" aria-controls="panel-cn" data-tab-target="cn">A 股市场 <span class="tab-en">CN Market</span></button>'
        '<button type="button" id="tab-btn-health" class="tab-btn" role="tab" aria-selected="false" aria-controls="panel-health" data-tab-target="health">数据源健康 <span class="tab-en">Data Health</span></button>'
        "</nav>\n"
        '<div class="header-status">'
        f'<span class="date-pill"><span class="dot-us"></span>美股 <strong>{_e(us_pill)}</strong></span>'
        f'<span class="date-pill"><span class="dot-cn"></span>A 股 <strong>{_e(cn_pill)}</strong></span>'
        "</div>\n"
        "</div>\n"
        "</header>\n"
        '<div class="meta-ribbon">\n'
        '<div class="wrap meta-ribbon-inner">\n'
        '<div class="meta-times">'
        f'<span>页面生成：<strong>{_e(gen_bj)}</strong></span>'
        f'<span>美股最新：<strong>{_e(us_pill)}</strong></span>'
        f'<span>A 股最新：<strong>{_e(cn_pill)}</strong></span>'
        "</div>\n"
        '<div class="temp-legend" aria-label="0到100情绪温度色阶图例">'
        '<span class="legend-label">情绪温度色阶：</span>'
        '<span class="legend-chip temp-hot"><span class="legend-dot"></span>≥80 极度乐观</span>'
        '<span class="legend-chip temp-warm"><span class="legend-dot"></span>60–79.9 偏乐观</span>'
        '<span class="legend-chip temp-neutral"><span class="legend-dot"></span>40–59.9 中性</span>'
        '<span class="legend-chip temp-cool"><span class="legend-dot"></span>20–39.9 偏恐慌</span>'
        '<span class="legend-chip temp-cold"><span class="legend-dot"></span>&lt;20 极度恐慌</span>'
        "</div>\n"
        "</div>\n"
        "</div>\n"
        '<main class="wrap">\n'
        f"{_render_overview_tab(view_model)}\n"
        f'{_render_market_tab("US", markets.get("US") or {})}\n'
        f'{_render_market_tab("CN", markets.get("CN") or {})}\n'
        f"{_render_health_tab(view_model)}\n"
        "</main>\n"
        "<footer>\n"
        '<div class="wrap">\n'
        "<div><strong>数据说明与归档：</strong>原始社媒采集快照、历史交易日账本与完整审计日志已自动归档至 Google Drive；本公开看板仅展示脱敏后的聚合情绪温度与平台健康统计。</div>\n"
        "<div><strong>隐私与收录策略：</strong>本页面已配置 <code>noindex,nofollow</code> 防搜索引擎收录，仅用于个人投研参考，不构成任何投资建议。</div>\n"
        "</div>\n"
        "</footer>\n"
        f'<script id="emotion-site-data" type="application/json">{data}</script>\n'
        f"<script>{SITE_JS}</script>\n"
        "</body>\n"
        "</html>\n"
    )
