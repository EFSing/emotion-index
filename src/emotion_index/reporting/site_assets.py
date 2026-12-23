"""浅色金融研报风双市场情绪看板样式表与交互脚本资产。"""

PLOTLY_CDN_URL = "https://cdn.plot.ly/plotly-2.35.2.min.js"

# 32x32 高对比度圆角深石板蓝徽章 + 红蓝双色多空情绪脉搏曲线（16x16 标签页下依然清晰锐利）
FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="32" height="32">'
    '<defs>'
    '<linearGradient id="p" x1="0%" y1="100%" x2="100%" y2="0%">'
    '<stop offset="0%" stop-color="#38bdf8"/>'
    '<stop offset="48%" stop-color="#2dd4bf"/>'
    '<stop offset="100%" stop-color="#f87171"/>'
    '</linearGradient>'
    '</defs>'
    '<rect x="1" y="1" width="30" height="30" rx="7.5" fill="#0f172a" stroke="#334155" stroke-width="1"/>'
    '<line x1="6" y1="16" x2="26" y2="16" stroke="#475569" stroke-width="1.4" stroke-linecap="round"/>'
    '<path d="M6.5 21L12 13L16.5 18.5L24.5 9.5" fill="none" stroke="url(#p)" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>'
    '<circle cx="6.5" cy="21" r="2.6" fill="#38bdf8"/>'
    '<circle cx="24.5" cy="9.5" r="3.1" fill="#ef4444" stroke="#f8fafc" stroke-width="1.2"/>'
    '</svg>'
)

FAVICON_DATA_URI = (
    "data:image/svg+xml,"
    + FAVICON_SVG.replace("%", "%25")
    .replace("#", "%23")
    .replace("<", "%3C")
    .replace(">", "%3E")
    .replace('"', "'")
    .replace(" ", "%20")
)

SITE_CSS = """
:root {
  color-scheme: light;
  --bg: #f6f7f9;
  --surface: #ffffff;
  --surface-subtle: #f8fafc;
  --surface-muted: #f1f5f9;
  --border: #e2e8f0;
  --border-subtle: #edf2f7;
  --text: #0f172a;
  --text-body: #334155;
  --muted: #64748b;
  --accent: #0f766e;
  --accent-soft: #f0fdfa;
  --accent-border: #99f6e4;
  --shadow-sm: 0 1px 2px rgba(15, 23, 42, 0.04);
  --shadow-md: 0 4px 14px rgba(15, 23, 42, 0.05);
  --radius-lg: 12px;
  --radius-md: 10px;
  --radius-sm: 6px;
  font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", system-ui, -apple-system, sans-serif;
  font-size: 15px;
  line-height: 1.6;
}

*, *::before, *::after { box-sizing: border-box; }
html { scroll-behavior: smooth; background: var(--bg); }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text-body);
  min-width: 0;
  -webkit-font-smoothing: antialiased;
  text-rendering: optimizeLegibility;
}
button, a, select { -webkit-tap-highlight-color: transparent; font-family: inherit; }
button, select { cursor: pointer; }
a { color: inherit; text-decoration: none; }
a:focus-visible, button:focus-visible, select:focus-visible, [tabindex]:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
h1, h2, h3, h4, p, figure, ul, ol, dl, dd { margin: 0; }
h1, h2, h3, h4 { color: var(--text); line-height: 1.3; }
.tabular, .kpi-value, .hero-score-val, .table td, .inspector-readout, .spread-val, .sector-score-num {
  font-variant-numeric: tabular-nums;
}

.wrap {
  width: min(1340px, 100% - 40px);
  margin-inline: auto;
  min-width: 0;
}

/* 0-100 情绪温度语义色阶 */
.temp-hot {
  --tone: #dc2626;
  --tone-bg: #fef2f2;
  --tone-border: #fecaca;
  --tone-bar: #dc2626;
}
.temp-warm {
  --tone: #ea580c;
  --tone-bg: #fff7ed;
  --tone-border: #fed7aa;
  --tone-bar: #ea580c;
}
.temp-neutral {
  --tone: #0f766e;
  --tone-bg: #f0fdfa;
  --tone-border: #99f6e4;
  --tone-bar: #0f766e;
}
.temp-cool {
  --tone: #0284c7;
  --tone-bg: #f0f9ff;
  --tone-border: #bae6fd;
  --tone-bar: #0284c7;
}
.temp-cold {
  --tone: #1d4ed8;
  --tone-bg: #eff6ff;
  --tone-border: #bfdbfe;
  --tone-bar: #1d4ed8;
}
.temp-none {
  --tone: #475569;
  --tone-bg: #f1f5f9;
  --tone-border: #cbd5e1;
  --tone-bar: #94a3b8;
}

/* 状态告警语义色 */
.st-ok {
  --tone: #047857;
  --tone-bg: #ecfdf5;
  --tone-border: #a7f3d0;
  --tone-bar: #10b981;
}
.st-warn {
  --tone: #b45309;
  --tone-bg: #fffbeb;
  --tone-border: #fde68a;
  --tone-bar: #f59e0b;
}
.st-danger {
  --tone: #b91c1c;
  --tone-bg: #fef2f2;
  --tone-border: #fecaca;
  --tone-bar: #ef4444;
}
.st-info {
  --tone: #0369a1;
  --tone-bg: #f0f9ff;
  --tone-border: #bae6fd;
  --tone-bar: #0284c7;
}
.st-muted {
  --tone: #475569;
  --tone-bg: #f1f5f9;
  --tone-border: #cbd5e1;
  --tone-bar: #94a3b8;
}

/* 顶部吸顶栏 */
.site-header {
  position: sticky;
  top: 0;
  z-index: 100;
  background: rgba(255, 255, 255, 0.94);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  border-bottom: 1px solid var(--border);
}
.header-inner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  min-height: 60px;
  padding-block: 8px;
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  flex-shrink: 0;
}
.brand-mark {
  width: 15px;
  height: 15px;
  border-radius: 3px;
  border: 2.5px solid var(--accent);
  background: var(--accent-soft);
  transform: rotate(45deg);
  flex-shrink: 0;
}
.brand-text {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.brand-title {
  font-size: 0.98rem;
  font-weight: 800;
  color: var(--text);
  letter-spacing: -0.015em;
  line-height: 1.2;
  white-space: nowrap;
}
.brand-sub {
  font-size: 0.7rem;
  font-weight: 550;
  color: var(--muted);
  letter-spacing: 0.015em;
  line-height: 1.25;
  white-space: nowrap;
}

.tab-nav {
  display: flex;
  align-items: center;
  gap: 4px;
  background: var(--surface-muted);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 3px;
  min-width: 0;
}
.tab-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 6px 12px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--muted);
  font-size: 0.82rem;
  font-weight: 650;
  white-space: nowrap;
  flex-shrink: 0;
  transition: background-color 0.14s ease, color 0.14s ease, border-color 0.14s ease, box-shadow 0.14s ease;
}
.tab-btn:hover {
  color: var(--text);
  background: rgba(255, 255, 255, 0.65);
}
.tab-btn.is-active {
  background: var(--surface);
  color: var(--accent);
  border-color: var(--border);
  box-shadow: var(--shadow-sm);
}
.tab-en {
  font-size: 0.7rem;
  font-weight: 550;
  opacity: 0.78;
}

.header-status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.date-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 9px;
  border-radius: 999px;
  font-size: 0.73rem;
  font-weight: 650;
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  color: var(--text-body);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.date-pill strong {
  color: var(--text);
  font-weight: 750;
}
.dot-us {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #1d4ed8;
  flex-shrink: 0;
}
.dot-cn {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #ea580c;
  flex-shrink: 0;
}

/* 顶部元信息与温度色阶图例条 */
.meta-ribbon {
  background: linear-gradient(180deg, #ffffff 0%, #f6f7f9 100%);
  border-bottom: 1px solid var(--border);
  padding: 10px 0;
}
.meta-ribbon-inner {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 16px;
  font-size: 0.76rem;
  color: var(--muted);
}
.meta-times {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 14px;
  font-variant-numeric: tabular-nums;
}
.meta-times strong {
  color: var(--text-body);
  font-weight: 650;
}
.temp-legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px 8px;
}
.legend-label {
  font-weight: 700;
  color: var(--text-body);
  white-space: nowrap;
}
.legend-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 0.7rem;
  font-weight: 650;
  color: var(--tone);
  background: var(--tone-bg);
  border: 1px solid var(--tone-border);
  white-space: nowrap;
}
.legend-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--tone-bar);
  flex-shrink: 0;
}

/* 主区域与 Tab 面板 */
main {
  padding: 18px 0 48px;
  min-width: 0;
}
.tab-panel {
  display: none;
  min-width: 0;
}
.tab-panel.is-active {
  display: block;
}

/* 通用徽章与标签 */
.badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 0.72rem;
  font-weight: 700;
  line-height: 1.45;
  color: var(--tone);
  background: var(--tone-bg);
  border: 1px solid var(--tone-border);
  white-space: nowrap;
  max-width: 100%;
  flex: 0 0 auto;
}
.micro-tag {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  padding: 2px 7px;
  border-radius: 5px;
  font-size: 0.71rem;
  font-weight: 650;
  background: var(--surface-muted);
  color: var(--text-body);
  border: 1px solid var(--border);
  white-space: normal;
  line-height: 1.45;
  overflow-wrap: anywhere;
  max-width: 100%;
}
.micro-tag.is-weekend {
  background: #eff6ff;
  color: #1d4ed8;
  border-color: #bfdbfe;
}
.micro-tag.is-accent {
  background: var(--accent-soft);
  color: var(--accent);
  border-color: var(--accent-border);
}
.micro-tag.is-warn {
  background: #fffbeb;
  color: #b45309;
  border-color: #fde68a;
}
.micro-tag.is-danger {
  background: #fef2f2;
  color: #b91c1c;
  border-color: #fecaca;
}
.micro-tag.is-broad {
  background: var(--accent-soft);
  color: #115e59;
  border-color: #ccfbf1;
}
.micro-tag.is-sector {
  background: #f1f5f9;
  color: #1e293b;
  border-color: #cbd5e1;
}
.micro-tag.is-unclassified {
  background: #f8fafc;
  color: #64748b;
  border-color: #e2e8f0;
  font-weight: 550;
}
.code-pill {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.68rem;
  font-weight: 600;
  padding: 0 5px;
  border-radius: 4px;
  background: rgba(15, 23, 42, 0.05);
  color: var(--text-body);
  overflow-wrap: anywhere;
  max-width: 100%;
}

/* 模块卡片外壳 */
.module {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 18px 20px;
  box-shadow: var(--shadow-sm);
  min-width: 0;
}
.module + .module {
  margin-top: 16px;
}
.module-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 16px;
  margin-bottom: 14px;
}
.module-head-main {
  min-width: 0;
  flex: 1 1 auto;
}
.module-title-row {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 10px;
  min-width: 0;
}
.module-title-row h2,
.module-title-row h3 {
  font-size: 1.06rem;
  font-weight: 750;
  color: var(--text);
}
.module-en {
  font-size: 0.78rem;
  font-weight: 550;
  color: var(--muted);
  letter-spacing: 0.01em;
}
.module-subtitle {
  margin-top: 3px;
  font-size: 0.82rem;
  color: var(--muted);
  line-height: 1.5;
}

/* 告警速览条 */
.alert-banner {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 16px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
  background: var(--surface);
  box-shadow: var(--shadow-sm);
  margin-bottom: 16px;
}
.alert-banner.is-calm {
  flex-direction: row;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  background: #f0fdfa;
  border-color: #99f6e4;
  color: #115e59;
  font-size: 0.84rem;
  font-weight: 600;
}
.alert-banner.is-active {
  background: #fffbeb;
  border-color: #fde68a;
}
.alert-banner.is-danger {
  background: #fef2f2;
  border-color: #fecaca;
}
.alert-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px 12px;
  font-size: 0.82rem;
  font-weight: 750;
  color: var(--text);
}
.alert-list {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}
.alert-item {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 4px 10px;
  border-radius: var(--radius-sm);
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--tone);
  background: var(--surface);
  border: 1px solid var(--tone-border);
  max-width: 100%;
  overflow-wrap: anywhere;
}
.alert-mkt {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 0.7rem;
  font-weight: 750;
  background: var(--tone-bg);
  color: var(--tone);
}

/* 跨市场情绪差条 */
.spread-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 16px;
  padding: 11px 16px;
  border-radius: var(--radius-md);
  background: var(--surface);
  border: 1px solid var(--border);
  border-left: 4px solid var(--accent);
  box-shadow: var(--shadow-sm);
  margin-bottom: 16px;
}
.spread-main {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px 12px;
}
.spread-title {
  font-size: 0.86rem;
  font-weight: 750;
  color: var(--text);
}
.spread-en {
  font-size: 0.74rem;
  color: var(--muted);
  font-weight: 550;
}
.spread-val {
  font-size: 1.05rem;
  font-weight: 800;
  color: var(--text);
}
.spread-note {
  font-size: 0.81rem;
  color: var(--text-body);
}

/* 通用网格 */
.grid-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  min-width: 0;
}
.grid-4 {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  min-width: 0;
}

/* 市场总览对比主卡 */
.market-hero-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-top: 3.5px solid var(--tone-bar, #94a3b8);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-sm);
  display: flex;
  flex-direction: column;
  overflow: clip;
  min-width: 0;
}
.market-hero-body {
  padding: 16px 18px 14px;
  display: flex;
  flex-direction: column;
  gap: 11px;
  flex: 1 0 auto;
  min-width: 0;
}
.market-hero-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 12px;
}
.market-hero-title {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.market-hero-title h3 {
  font-size: 1.08rem;
  font-weight: 800;
  color: var(--text);
  display: flex;
  align-items: center;
  gap: 8px;
}
.market-hero-en {
  font-size: 0.74rem;
  color: var(--muted);
  font-weight: 550;
}
.market-hero-badges {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.hero-score-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 14px;
}
.hero-score-primary {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px;
}
.hero-score-val {
  font-size: clamp(1.85rem, 3vw, 2.35rem);
  font-weight: 850;
  line-height: 1.1;
  color: var(--text);
  letter-spacing: -0.025em;
}
.hero-score-unit {
  font-size: 0.82rem;
  color: var(--muted);
  font-weight: 600;
}
.delta-pill {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 2px 8px;
  border-radius: 6px;
  font-size: 0.76rem;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.delta-up {
  background: #fef2f2;
  color: #dc2626;
  border: 1px solid #fecaca;
}
.delta-down {
  background: #f0f9ff;
  color: #0284c7;
  border: 1px solid #bae6fd;
}
.delta-flat {
  background: var(--surface-muted);
  color: var(--muted);
  border: 1px solid var(--border);
}

.weekend-close-row {
  padding: 7px 10px;
  border-radius: var(--radius-sm);
  background: #f8fafc;
  border: 1px dashed #93c5fd;
  font-size: 0.79rem;
  color: var(--text-body);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px 10px;
  font-variant-numeric: tabular-nums;
}
.weekend-close-row strong {
  color: var(--text);
  font-weight: 750;
}

/* 0-100 情绪温度刻度条 */
.temp-gauge {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.temp-gauge-track {
  position: relative;
  height: 8px;
  border-radius: 999px;
  background: linear-gradient(90deg, #1d4ed8 0%, #0284c7 25%, #0f766e 50%, #ea580c 75%, #dc2626 100%);
  opacity: 0.88;
}
.temp-gauge-marker {
  position: absolute;
  top: 50%;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: #ffffff;
  border: 3px solid var(--tone-bar, #0f172a);
  box-shadow: 0 1px 4px rgba(15, 23, 42, 0.3);
  transform: translate(-50%, -50%);
}
.temp-gauge-scale {
  display: flex;
  justify-content: space-between;
  font-size: 0.67rem;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}

/* 三轨微指标行 */
.micro-tracks {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}
.micro-track-box {
  background: var(--surface-subtle);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 7px 9px;
  min-width: 0;
}
.micro-track-label {
  font-size: 0.71rem;
  color: var(--muted);
  font-weight: 600;
  line-height: 1.3;
}
.micro-track-val {
  margin-top: 2px;
  font-size: 0.92rem;
  font-weight: 750;
  color: var(--text);
  font-variant-numeric: tabular-nums;
}

.hero-card-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding-top: 4px;
}
.hero-meta-note {
  font-size: 0.74rem;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}
.action-link-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 12px;
  border-radius: 7px;
  border: 1px solid var(--accent-border);
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 0.78rem;
  font-weight: 700;
  transition: background-color 0.14s ease, border-color 0.14s ease;
}
.action-link-btn:hover {
  background: #ccfbf1;
  border-color: #5eead4;
}

/* 常驻 2 行中文白话解读区 */
.explainer {
  margin-top: auto;
  background: var(--surface-subtle);
  border-top: 1px solid var(--border-subtle);
  padding: 9px 14px 10px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 0.78rem;
  line-height: 1.5;
  color: var(--text-body);
}
.explainer p {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 7px;
  align-items: baseline;
}
.exp-tag {
  display: inline-block;
  padding: 0 6px;
  border-radius: 4px;
  font-size: 0.68rem;
  font-weight: 700;
  line-height: 1.65;
  white-space: nowrap;
}
.exp-tag-what {
  background: #e2e8f0;
  color: #334155;
}
.exp-tag-now {
  background: var(--tone-bg, #f1f5f9);
  color: var(--tone, #475569);
  border: 1px solid var(--tone-border, #cbd5e1);
}
.exp-text {
  min-width: 0;
  overflow-wrap: anywhere;
}

/* 单市场工具栏与历史日期选择器 */
.market-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 16px;
  padding: 14px 18px;
  border-radius: var(--radius-lg);
  background: var(--surface);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-sm);
  margin-bottom: 14px;
}
.market-toolbar-left {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.market-toolbar-title {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px 10px;
}
.market-toolbar-title h2 {
  font-size: 1.15rem;
  font-weight: 800;
  color: var(--text);
}
.market-toolbar-badges {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.snapshot-picker {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.snapshot-picker-label {
  font-size: 0.76rem;
  font-weight: 650;
  color: var(--muted);
  white-space: nowrap;
}
.snapshot-select {
  min-height: 32px;
  padding: 4px 10px;
  border-radius: 7px;
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  color: var(--text);
  font-size: 0.8rem;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
}
.snapshot-select:hover {
  border-color: #94a3b8;
}
.picker-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 32px;
  padding: 0 10px;
  border-radius: 7px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-body);
  font-size: 0.76rem;
  font-weight: 650;
  white-space: nowrap;
  transition: background-color 0.14s ease, border-color 0.14s ease, color 0.14s ease;
}
.picker-btn:hover:not(:disabled) {
  background: var(--accent-soft);
  border-color: var(--accent-border);
  color: var(--accent);
}
.picker-btn:disabled {
  opacity: 0.42;
  cursor: default;
}
.picker-btn.is-latest {
  background: var(--accent-soft);
  border-color: var(--accent-border);
  color: var(--accent);
}

/* 快照要点条 */
.takeaway-strip {
  padding: 12px 16px;
  border-radius: var(--radius-md);
  background: var(--surface);
  border: 1px solid var(--border);
  border-left: 4px solid var(--accent);
  box-shadow: var(--shadow-sm);
  margin-bottom: 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.takeaway-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 14px;
  font-size: 0.76rem;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}
.takeaway-bullets {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  font-size: 0.83rem;
  color: var(--text);
  font-weight: 550;
}
.takeaway-bullets span::before {
  content: "• ";
  color: var(--accent);
  font-weight: 800;
}
.flag-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

/* 核心指标 4 卡 */
.kpi-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-top: 3px solid var(--tone-bar, #94a3b8);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-sm);
  display: flex;
  flex-direction: column;
  overflow: clip;
  min-width: 0;
}
.kpi-card-body {
  padding: 13px 14px 11px;
  display: flex;
  flex-direction: column;
  gap: 7px;
  flex: 1 0 auto;
  min-width: 0;
}
.kpi-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 5px 8px;
}
.kpi-titles {
  min-width: 0;
  flex: 1 1 130px;
}
.kpi-titles h3 {
  font-size: 0.92rem;
  font-weight: 750;
  color: var(--text);
}
.kpi-en {
  font-size: 0.71rem;
  color: var(--muted);
  font-weight: 500;
  line-height: 1.3;
  margin-top: 1px;
}
.kpi-value {
  font-size: clamp(1.38rem, 2vw, 1.72rem);
  font-weight: 850;
  color: var(--text);
  line-height: 1.15;
  letter-spacing: -0.02em;
}
.kpi-unit {
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--muted);
  margin-left: 3px;
}
.kpi-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 3px 10px;
  font-size: 0.75rem;
  color: var(--text-body);
  font-variant-numeric: tabular-nums;
}
.kpi-desc {
  font-size: 0.73rem;
  color: var(--muted);
  line-height: 1.45;
}

/* 风格板块卡片 */
.sector-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-top: 3px solid var(--tone-bar, #94a3b8);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-sm);
  display: flex;
  flex-direction: column;
  overflow: clip;
  min-width: 0;
}
.sector-body {
  padding: 14px 16px 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  flex: 1 0 auto;
  min-width: 0;
}
.sector-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px 10px;
}
.sector-titles h3 {
  font-size: 0.98rem;
  font-weight: 800;
  color: var(--text);
}
.sector-en {
  font-size: 0.73rem;
  color: var(--muted);
  font-weight: 550;
}
.sector-badges {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}
.sector-score-line {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px 12px;
}
.sector-score-num {
  font-size: 1.48rem;
  font-weight: 850;
  color: var(--text);
  line-height: 1.15;
}
.sector-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 7px;
}
.sector-metric-cell {
  background: var(--surface-subtle);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 6px 8px;
  min-width: 0;
}
.sector-metric-k {
  font-size: 0.69rem;
  color: var(--muted);
  font-weight: 600;
}
.sector-metric-v {
  margin-top: 1px;
  font-size: 0.84rem;
  font-weight: 750;
  color: var(--text);
  font-variant-numeric: tabular-nums;
}
.sector-tickers {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  font-size: 0.72rem;
  color: var(--muted);
}
.sector-tickers-empty {
  font-size: 0.71rem;
  color: #94a3b8;
  font-style: italic;
}
.ticker-pill {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 4px;
  background: var(--surface-muted);
  border: 1px solid var(--border);
  color: var(--text-body);
  font-size: 0.7rem;
  font-weight: 600;
  max-width: 100%;
  overflow-wrap: anywhere;
}
.industry-badge {
  display: inline-flex;
  align-items: center;
  padding: 0 6px;
  border-radius: 4px;
  background: #eef2f7;
  color: #334155;
  border: 1px solid #d5dee8;
  font-size: 0.67rem;
  font-weight: 600;
  line-height: 1.55;
  white-space: nowrap;
  max-width: 100%;
}
.dt-badge {
  display: inline-flex;
  align-items: center;
  padding: 0 6px;
  border-radius: 4px;
  font-size: 0.67rem;
  font-weight: 700;
  line-height: 1.55;
  white-space: nowrap;
  max-width: 100%;
}
.dt-badge.is-today {
  background: #fff1f2;
  color: #be123c;
  border: 1px solid #fda4af;
}
.dt-badge.is-recent {
  background: #fffbeb;
  color: #b45309;
  border: 1px solid #fcd34d;
}
.consensus-dt-meta {
  padding-left: 30px;
  font-size: 0.7rem;
  color: #9a3412;
  line-height: 1.4;
  overflow-wrap: anywhere;
}
.consensus-contested-head {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.consensus-contested-head .consensus-dt-meta {
  padding-left: 0;
}

/* 日频多空占比条（全站统一：红看多 / 灰中性 / 蓝看空） */
.dir-bar-wrap {
  margin-top: 2px;
  padding-top: 7px;
  border-top: 1px dashed var(--border-subtle);
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.dir-bar-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  min-width: 0;
}
.dir-bar-label {
  font-size: 0.69rem;
  font-weight: 600;
  color: var(--muted);
}
.dir-sample-meta {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex-shrink: 0;
}
.dir-sample-n {
  font-size: 0.69rem;
  font-weight: 600;
  color: var(--muted);
}
.dir-sample-warn {
  display: inline-flex;
  align-items: center;
  padding: 0 5px;
  border-radius: 4px;
  font-size: 0.65rem;
  font-weight: 650;
  line-height: 1.5;
  background: #fffbeb;
  color: #92400e;
  border: 1px solid #fde68a;
  white-space: nowrap;
}
.dir-bar-track {
  display: flex;
  width: 100%;
  height: 6px;
  border-radius: 999px;
  overflow: clip;
  background: #f1f5f9;
  gap: 1px;
}
.dir-seg {
  display: block;
  height: 100%;
  min-width: 2px;
}
.dir-seg.is-bull { background: #dc2626; }
.dir-seg.is-neut { background: #cbd5e1; }
.dir-seg.is-bear { background: #1d4ed8; }
.dir-bar-readout {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 1px 6px;
  font-size: 0.7rem;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  line-height: 1.4;
}
.dir-stat {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}
.dir-stat strong {
  color: var(--text);
  font-weight: 700;
}
.dir-stat.is-bull strong { color: #b91c1c; }
.dir-stat.is-bear strong { color: #1d4ed8; }
.dir-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
}
.dir-stat.is-bull .dir-dot { background: #dc2626; }
.dir-stat.is-neut .dir-dot { background: #94a3b8; }
.dir-stat.is-bear .dir-dot { background: #1d4ed8; }
.dir-sep {
  color: #cbd5e1;
  font-weight: 700;
}

/* 近 5 日情绪多空共识榜 */
.consensus-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
  margin-bottom: 12px;
}
.consensus-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  align-items: stretch;
  min-width: 0;
}
.consensus-col {
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 12px 14px;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.consensus-col-bull {
  border-top: 2.5px solid #dc2626;
}
.consensus-col-bear {
  border-top: 2.5px solid #1d4ed8;
}
.consensus-col-contested {
  margin-top: 14px;
  width: 100%;
  border-top: 2.5px solid #64748b;
}
.consensus-col-contested.is-empty {
  flex-direction: row;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px 12px;
  padding: 9px 14px;
  background: var(--surface-subtle);
  border-top-color: #94a3b8;
}
.consensus-col-contested.is-empty .consensus-col-head {
  padding-bottom: 0;
  margin-bottom: 0;
  border-bottom: 0;
}
.consensus-contested-empty-text {
  font-size: 0.78rem;
  color: var(--muted);
}
.consensus-col-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px 8px;
  padding-bottom: 9px;
  margin-bottom: 6px;
  border-bottom: 1px solid var(--border-subtle);
}
.consensus-col-title {
  display: inline-flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 0.9rem;
  font-weight: 750;
  color: var(--text);
  min-width: 0;
}
.consensus-col-en {
  font-size: 0.7rem;
  font-weight: 500;
  color: var(--muted);
}
.consensus-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
  align-self: center;
}
.consensus-dot.is-bull { background: #dc2626; }
.consensus-dot.is-bear { background: #1d4ed8; }
.consensus-dot.is-contested {
  background: linear-gradient(90deg, #dc2626 50%, #1d4ed8 50%);
}
.consensus-count-pill {
  display: inline-flex;
  align-items: center;
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 0.69rem;
  font-weight: 700;
  white-space: nowrap;
  flex-shrink: 0;
}
.consensus-count-pill.is-bull {
  background: #fef2f2;
  color: #b91c1c;
  border: 1px solid #fecaca;
}
.consensus-count-pill.is-bear {
  background: #eff6ff;
  color: #1d4ed8;
  border: 1px solid #bfdbfe;
}
.consensus-count-pill.is-contested {
  background: #f1f5f9;
  color: #475569;
  border: 1px solid #cbd5e1;
}
.consensus-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
}
.contested-list {
  list-style: none;
  margin: 4px 0 0;
  padding: 0;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 10px;
  min-width: 0;
}
.consensus-item {
  padding: 8px 0;
  border-bottom: 1px solid var(--border-subtle);
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.consensus-item:last-child {
  border-bottom: 0;
  padding-bottom: 2px;
}
.consensus-item-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px 10px;
  min-width: 0;
}
.consensus-item-left {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  min-width: 0;
  flex: 1 1 auto;
}
.consensus-rank {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  font-size: 0.72rem;
  font-weight: 700;
  color: #64748b;
  background: #f1f5f9;
  border: 1px solid #e2e8f0;
  flex-shrink: 0;
  margin-top: 1px;
}
.consensus-item.is-bull .consensus-rank.is-top {
  background: #fef2f2;
  color: #b91c1c;
  border-color: #fecaca;
}
.consensus-item.is-bear .consensus-rank.is-top {
  background: #eff6ff;
  color: #1d4ed8;
  border-color: #bfdbfe;
}
.consensus-name-wrap {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 2px 6px;
  min-width: 0;
  line-height: 1.4;
}
.consensus-name {
  font-size: 0.87rem;
  font-weight: 700;
  color: var(--text);
  overflow-wrap: anywhere;
}
.consensus-code {
  font-size: 0.73rem;
  font-weight: 550;
  color: var(--muted);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.consensus-stat {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  flex: 0 0 auto;
  white-space: nowrap;
  line-height: 1.2;
}
.consensus-ratio {
  font-size: 0.96rem;
  font-weight: 800;
}
.consensus-item.is-bull .consensus-ratio { color: #b91c1c; }
.consensus-item.is-bear .consensus-ratio { color: #1d4ed8; }
.consensus-n {
  font-size: 0.68rem;
  color: var(--muted);
  margin-top: 2px;
}
.consensus-reason {
  padding-left: 30px;
  font-size: 0.76rem;
  color: #64748b;
  line-height: 1.45;
  overflow-wrap: anywhere;
}
.contested-item {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 7px;
  min-width: 0;
  transition: border-color 0.14s ease;
}
.contested-item:hover {
  border-color: #cbd5e1;
}
.contested-right {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 5px;
  min-width: 0;
}
.contested-readout {
  font-size: 0.78rem;
  font-weight: 700;
  color: var(--muted);
  white-space: nowrap;
}
.contested-readout .is-bull { color: #b91c1c; }
.contested-readout .is-bear { color: #1d4ed8; }
.contested-bar {
  display: flex;
  width: 100%;
  height: 6px;
  border-radius: 999px;
  overflow: clip;
  background: #e2e8f0;
  gap: 1px;
}
.contested-list.is-single .contested-item {
  flex-direction: row;
  align-items: center;
  justify-content: space-between;
  gap: 10px 18px;
}
.contested-list.is-single .contested-right {
  flex: 0 0 260px;
  max-width: 52%;
  align-items: flex-end;
}
.contested-seg {
  display: block;
  height: 100%;
}
.contested-seg.is-bull { background: #dc2626; }
.contested-seg.is-bear { background: #1d4ed8; }
.consensus-col-empty {
  padding: 18px 10px;
  text-align: center;
  font-size: 0.78rem;
  color: var(--muted);
  border-radius: var(--radius-sm);
  background: var(--surface);
  border: 1px dashed var(--border);
}
.consensus-col-empty.is-compact {
  padding: 10px;
}
.consensus-empty {
  padding: 22px 16px;
  text-align: center;
  border-radius: var(--radius-md);
  background: var(--surface-subtle);
  border: 1px dashed var(--border);
  color: var(--muted);
}
.consensus-empty-title {
  font-size: 0.86rem;
  font-weight: 650;
  color: var(--text-body);
}
.consensus-empty-sub {
  margin-top: 4px;
  font-size: 0.76rem;
  color: var(--muted);
}
.consensus-transparency {
  margin-top: 12px;
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  background: var(--surface-subtle);
  border: 1px solid var(--border-subtle);
  font-size: 0.75rem;
  color: var(--muted);
  line-height: 1.5;
}
.consensus-transparency strong {
  color: var(--text-body);
  font-weight: 700;
}
.consensus-footnote {
  margin-top: 8px;
  font-size: 0.72rem;
  color: #64748b;
  line-height: 1.5;
}

/* 图表容器、区间切换、读数步进条与移动端防误触 */
.charts-stack {
  display: flex;
  flex-direction: column;
  gap: 14px;
  margin-top: 16px;
  min-width: 0;
}
.chart-panel {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 12px 12px 6px;
  box-shadow: var(--shadow-sm);
  min-width: 0;
  overflow: clip;
}
.chart-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 12px;
  padding: 0 4px 6px;
}
.chart-title-wrap {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 8px;
  min-width: 0;
}
.chart-title-zh {
  font-size: 0.92rem;
  font-weight: 750;
  color: var(--text);
}
.chart-title-en {
  font-size: 0.73rem;
  font-weight: 550;
  color: var(--muted);
}

.range-group {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 2px;
  border-radius: 7px;
  background: var(--surface-muted);
  border: 1px solid var(--border);
  flex-shrink: 0;
}
.range-btn {
  border: 1px solid transparent;
  background: transparent;
  color: var(--muted);
  font-size: 0.73rem;
  font-weight: 700;
  padding: 3px 9px;
  border-radius: 5px;
  white-space: nowrap;
  transition: all 0.14s ease;
}
.range-btn:hover {
  color: var(--text);
}
.range-btn[aria-pressed="true"] {
  background: var(--surface);
  color: var(--accent);
  border-color: var(--border);
  box-shadow: var(--shadow-sm);
}

.chart-inspector {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px 10px;
  margin: 2px 2px 6px;
  padding: 6px 10px;
  border-radius: var(--radius-sm);
  background: var(--surface-subtle);
  border: 1px solid var(--border-subtle);
  font-size: 0.75rem;
  line-height: 1.45;
  min-width: 0;
}
.inspector-readout {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
  min-width: 0;
  flex: 1 1 auto;
}
.inspector-x {
  font-weight: 750;
  color: var(--text);
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 4px;
  padding: 1px 7px;
  font-size: 0.73rem;
  flex-shrink: 0;
}
.inspector-items {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px 10px;
  min-width: 0;
}
.inspector-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--text-body);
  min-width: 0;
}
.inspector-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}
.inspector-name {
  color: var(--muted);
  font-weight: 550;
}
.inspector-val {
  color: var(--text);
  font-weight: 750;
  white-space: nowrap;
}
.inspector-controls {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}
.inspector-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 28px;
  min-width: 30px;
  padding: 0 7px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-body);
  font-size: 0.74rem;
  font-weight: 700;
  line-height: 1;
  white-space: nowrap;
  transition: background-color 0.14s ease, border-color 0.14s ease, color 0.14s ease;
}
.inspector-btn:hover:not(:disabled) {
  background: var(--accent-soft);
  border-color: var(--accent-border);
  color: var(--accent);
}
.inspector-btn:disabled {
  opacity: 0.42;
  cursor: default;
}
.inspector-latest {
  padding: 0 9px;
  font-size: 0.72rem;
}
.inspector-latest[data-at-latest="true"] {
  background: var(--accent-soft);
  border-color: var(--accent-border);
  color: var(--accent);
  opacity: 0.85;
}

.plot {
  width: 100%;
  max-width: 100%;
  height: 320px;
  min-width: 0;
  touch-action: pan-y !important;
  user-select: none;
  -webkit-user-select: none;
}
.plot.plot-empty {
  height: auto !important;
  min-height: 84px;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px 16px;
  text-align: center;
  color: var(--muted);
  font-size: 0.82rem;
  background: var(--surface-subtle);
  border: 1px dashed var(--border);
  border-radius: var(--radius-sm);
  margin: 4px 2px 8px;
  line-height: 1.55;
}
.js-plotly-plot,
.js-plotly-plot .plotly,
.js-plotly-plot .svg-container {
  max-width: 100% !important;
}
.js-plotly-plot,
.js-plotly-plot .plotly,
.js-plotly-plot .svg-container,
.js-plotly-plot .main-svg,
.js-plotly-plot .draglayer,
.js-plotly-plot .nsewdrag {
  touch-action: pan-y !important;
}
.js-plotly-plot .nsewdrag {
  cursor: pointer !important;
}

/* 数据表与移动端卡片表格工艺 */
.table-wrap {
  width: 100%;
  min-width: 0;
  overflow-x: auto;
}
.table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.82rem;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  overflow: clip;
}
.table th {
  text-align: left;
  font-weight: 700;
  color: var(--muted);
  background: var(--surface-subtle);
  padding: 9px 11px;
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
  font-size: 0.77rem;
}
.table td {
  padding: 9px 11px;
  border-bottom: 1px solid var(--border-subtle);
  vertical-align: top;
  color: var(--text-body);
  overflow-wrap: anywhere;
}
.table td .td-val {
  display: block;
  min-width: 0;
}
.table th.num,
.table td.num {
  text-align: right;
  white-space: nowrap;
}
.table td.num .td-val {
  text-align: right;
}
.table .td-title {
  font-weight: 700;
  color: var(--text);
}
.table .td-sub {
  display: block;
  font-size: 0.72rem;
  color: var(--muted);
  margin-top: 1px;
}
.table tbody tr:last-child td {
  border-bottom: 0;
}
.table tbody tr:hover {
  background: #f8fafc;
}
.empty-box {
  padding: 24px 16px;
  text-align: center;
  border-radius: var(--radius-md);
  background: var(--surface-subtle);
  border: 1px dashed var(--border);
  color: var(--muted);
  font-size: 0.84rem;
}
.empty-row {
  text-align: center;
  color: var(--muted);
  padding: 20px 12px !important;
}

/* 盘面锚审计与健康卡片 */
.health-stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}
.health-stat {
  background: var(--surface);
  border: 1px solid var(--border);
  border-left: 3.5px solid var(--tone-bar, #94a3b8);
  border-radius: var(--radius-md);
  padding: 12px 14px;
  box-shadow: var(--shadow-sm);
}
.health-stat-label {
  font-size: 0.76rem;
  font-weight: 650;
  color: var(--muted);
}
.health-stat-en {
  font-size: 0.68rem;
  color: var(--muted);
}
.health-stat-val {
  margin-top: 4px;
  font-size: 1.48rem;
  font-weight: 850;
  color: var(--text);
  font-variant-numeric: tabular-nums;
}

.audit-card {
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.audit-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}
.audit-head h3 {
  font-size: 0.96rem;
  font-weight: 750;
}
.audit-kv {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 14px;
  font-size: 0.8rem;
}
.audit-kv-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.audit-k {
  font-size: 0.71rem;
  color: var(--muted);
  font-weight: 600;
}
.audit-v {
  font-weight: 650;
  color: var(--text);
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.pill-list {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.anchor-inline-strip {
  margin-top: 12px;
  padding: 10px 14px;
  border-radius: var(--radius-sm);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 14px;
  font-size: 0.78rem;
}

/* 页脚 */
footer {
  border-top: 1px solid var(--border);
  background: var(--surface);
  padding: 20px 0 30px;
  color: var(--muted);
  font-size: 0.79rem;
  line-height: 1.65;
}
footer .wrap {
  display: flex;
  flex-direction: column;
  gap: 5px;
}
footer strong {
  color: var(--text-body);
}

/* 响应式断点 */
@media (max-width: 1100px) {
  .header-inner {
    flex-wrap: wrap;
    row-gap: 8px;
  }
  .header-status {
    display: none;
  }
  .grid-4 {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .contested-list {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 820px) {
  .wrap {
    width: calc(100% - 26px);
  }
  .grid-2 {
    grid-template-columns: minmax(0, 1fr);
  }
  .consensus-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .contested-list {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .contested-list.is-single {
    grid-template-columns: minmax(0, 1fr);
  }
  .health-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .audit-kv {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 600px) {
  .wrap {
    width: calc(100% - 20px);
  }
  .header-inner {
    min-height: 0;
    padding-block: 7px;
    gap: 6px;
    flex-direction: column;
    align-items: stretch;
  }
  .brand-title {
    font-size: 0.9rem;
  }
  .brand-sub {
    font-size: 0.66rem;
  }
  .tab-nav {
    width: 100%;
    overflow-x: auto;
    white-space: nowrap;
    -webkit-overflow-scrolling: touch;
    scrollbar-width: none;
    padding: 3px;
  }
  .tab-nav::-webkit-scrollbar {
    display: none;
  }
  .tab-btn {
    padding: 5px 10px;
    font-size: 0.77rem;
  }
  .tab-en {
    display: none;
  }
  .meta-ribbon {
    padding: 8px 0;
  }
  .meta-ribbon-inner {
    font-size: 0.72rem;
    gap: 6px;
  }
  main {
    padding: 12px 0 36px;
  }
  .module {
    padding: 13px 12px;
    border-radius: 10px;
  }
  .grid-4 {
    grid-template-columns: minmax(0, 1fr);
    gap: 10px;
  }
  .market-hero-body {
    padding: 13px 14px 11px;
  }
  .micro-tracks {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 6px;
  }
  .micro-track-box {
    padding: 6px 7px;
  }
  .micro-track-val {
    font-size: 0.84rem;
  }
  .market-toolbar {
    padding: 12px 13px;
  }
  .snapshot-picker {
    width: 100%;
  }
  .snapshot-select {
    flex: 1 1 150px;
    min-width: 0;
  }
  .sector-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .consensus-col {
    padding: 11px 11px;
  }
  .consensus-col-contested.is-empty {
    padding: 9px 11px;
  }
  .consensus-reason {
    padding-left: 28px;
    font-size: 0.74rem;
  }
  .consensus-dt-meta {
    padding-left: 28px;
    font-size: 0.68rem;
  }
  .consensus-contested-head {
    flex: 1 1 auto;
    min-width: 0;
  }
  .consensus-contested-head .consensus-dt-meta {
    padding-left: 0;
  }
  .industry-badge,
  .dt-badge {
    font-size: 0.64rem;
    white-space: normal;
  }
  .contested-list {
    grid-template-columns: minmax(0, 1fr);
    gap: 0;
    margin-top: 0;
  }
  .contested-item,
  .contested-list.is-single .contested-item {
    background: transparent;
    border: 0;
    border-bottom: 1px solid var(--border-subtle);
    border-radius: 0;
    padding: 8px 0;
    flex-direction: row;
    align-items: center;
    justify-content: space-between;
    gap: 8px 10px;
  }
  .contested-item:last-child {
    border-bottom: 0;
    padding-bottom: 2px;
  }
  .contested-right,
  .contested-list.is-single .contested-right {
    flex: 0 0 auto;
    max-width: none;
    align-items: flex-end;
    gap: 4px;
  }
  .contested-readout {
    font-size: 0.74rem;
  }
  .contested-bar {
    width: 76px;
    height: 5px;
  }
  .chart-panel {
    padding: 10px 6px 4px;
  }
  .chart-inspector {
    flex-direction: column;
    align-items: stretch;
    gap: 6px;
    padding: 6px 8px;
    font-size: 0.72rem;
  }
  .inspector-controls {
    justify-content: flex-end;
  }
  .plot {
    height: 260px;
  }

  /* 移动端卡片化表格，零溢出且 .td-val 杜绝子节点掉列 */
  .table-wrap {
    overflow-x: visible;
  }
  .table,
  .table tbody,
  .table tr,
  .table td {
    display: block;
    width: 100%;
  }
  .table thead {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: clip;
    clip-path: inset(50%);
  }
  .table tr {
    border-bottom: 1px solid var(--border);
    padding: 9px 8px;
  }
  .table tr:last-child {
    border-bottom: 0;
  }
  .table td {
    display: grid;
    grid-template-columns: minmax(0, 88px) minmax(0, 1fr);
    gap: 4px 10px;
    align-items: start;
    justify-items: start;
    padding: 4px 2px;
    border: 0;
    text-align: left !important;
    white-space: normal !important;
  }
  .table td.num .td-val {
    text-align: left;
  }
  .table td::before {
    content: attr(data-label);
    grid-column: 1;
    color: var(--muted);
    font-weight: 650;
    font-size: 0.74rem;
    line-height: 1.5;
  }
  .table td > * {
    grid-column: 2;
    justify-self: start;
    min-width: 0;
    max-width: 100%;
  }
  .table td > .td-val {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 2px;
    width: 100%;
    min-width: 0;
    line-height: 1.5;
  }
  .table td .badge,
  .table td .micro-tag {
    width: auto;
    max-width: 100%;
    align-self: flex-start;
  }
  .table td.empty-row {
    display: block;
    text-align: center !important;
  }
  .table td.empty-row::before {
    content: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  html { scroll-behavior: auto; }
  * { transition-duration: 0.001ms !important; }
}
"""

SITE_JS = r"""
document.addEventListener('DOMContentLoaded', () => {
  const dataEl = document.getElementById('emotion-site-data');
  if (!dataEl) {
    document.documentElement.dataset.dashboardReady = 'true';
    return;
  }
  let model = null;
  try {
    model = JSON.parse(dataEl.textContent || '{}');
  } catch {
    document.documentElement.dataset.dashboardReady = 'true';
    return;
  }
  if (!model || typeof model !== 'object' || !model.markets) {
    document.documentElement.dataset.dashboardReady = 'true';
    return;
  }

  const SECTOR_ORDER = ['TECH_GROWTH', 'CYCLICAL_FINANCE', 'DEFENSIVE_DIVIDEND', 'HIGH_BETA_THEME'];
  const SECTOR_LABELS = {
    TECH_GROWTH: '科技成长',
    CYCLICAL_FINANCE: '顺周期与金融',
    DEFENSIVE_DIVIDEND: '防御红利',
    HIGH_BETA_THEME: '高弹性题材与小盘',
  };
  const SECTOR_COLORS = {
    TECH_GROWTH: '#2563eb',
    CYCLICAL_FINANCE: '#ea580c',
    DEFENSIVE_DIVIDEND: '#0f766e',
    HIGH_BETA_THEME: '#9333ea',
  };
  const PLATFORM_STATUS_MAP = {
    VERIFIED: { label: '已校验', cls: 'st-ok' },
    SNAPSHOT_MISSING: { label: '未提供', cls: 'st-muted' },
    SNAPSHOT_AFTER_CUTOFF: { label: '晚于截止', cls: 'st-warn' },
    SNAPSHOT_INVALID: { label: '快照异常', cls: 'st-danger' },
    SNAPSHOT_UNREADABLE_OR_INVALID: { label: '无法解析', cls: 'st-danger' },
    WEEKEND_MARKET_CLOSED: { label: '周末休市', cls: 'st-info' },
  };
  const FLAG_MAP = {
    DEGRADED_LEXICON: '部分或全部帖子回退至双语词典打分',
    XHS_NOT_PROVIDED: '本日未导入小红书可选校准样本（已按自动公开源重算权重）',
    XHS_NOT_SCORED: '已导入小红书样本，但本日未参与打分',
    XUEQIU_COOKIE_EXPIRED_OR_UNAUTHORIZED: '雪球凭证过期或未授权，本日已跳过雪球并重算权重',
    DOUYIN_AUTH_REQUIRED: '抖音登录凭据过期或缺失，本日已跳过抖音并重算权重',
    SOCIAL_OVERHEATED_VS_MARKET_WEAK: '社交情绪过热但盘面偏弱（留意预期透支 / 诱多风险）',
    SOCIAL_PANIC_VS_MARKET_RESILIENT: '社交情绪恐慌但盘面仍有韧性（留意情绪冰点 / 反向信号）',
    EXTREME_EUPHORIA_WARNING: '社交情绪进入极度狂热区间（≥ 80）',
    EXTREME_CAPITULATION_ALERT: '社交情绪进入极度恐慌区间（≤ 20）',
    WARMUP: '历史样本不足 5 日（冷启动预热期）',
    ZERO_VARIANCE: '历史声量无波动方差',
    VOLUME_SPIKE: '讨论声量显著放大（Z ≥ +1.5）',
    VOLUME_COLD: '讨论声量明显冷清（Z ≤ -1.0）',
    NO_SOURCE_DATA: '缺少可用的声量观测',
  };
  const DANGER_FLAGS = new Set([
    'EXTREME_EUPHORIA_WARNING',
    'EXTREME_CAPITULATION_ALERT',
    'SOCIAL_OVERHEATED_VS_MARKET_WEAK',
    'DEGRADED_LEXICON',
    'XUEQIU_COOKIE_EXPIRED_OR_UNAUTHORIZED',
    'DOUYIN_AUTH_REQUIRED',
  ]);
  const INFO_FLAGS = new Set(['XHS_NOT_PROVIDED', 'XHS_NOT_SCORED', 'WARMUP']);
  const ANCHOR_NAMES = {
    CN: {
      sh000001: '上证指数',
      sh000300: '沪深300',
      sz399006: '创业板指',
      sh000688: '科创50',
      sh512800: '银行 ETF',
      sh510880: '红利 ETF',
      sh563300: '中证2000 ETF',
    },
    US: {
      cnn_fear_and_greed: 'CNN 恐慌贪婪指数',
      SPY: '标普500 ETF',
      QQQ: '纳指100 ETF',
      XLF: '金融板块 ETF',
      XLU: '公用事业 ETF',
      IWM: '罗素2000 ETF',
      '^VIX': 'VIX 恐慌指数',
    },
  };

  const isNum = (v) => typeof v === 'number' && Number.isFinite(v);
  const esc = (v) => String(v === null || v === undefined ? '' : v)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');

  const tempBand = (score) => {
    if (!isNum(score)) return { label: '暂无数据', cls: 'temp-none', color: '#94a3b8' };
    if (score >= 80) return { label: '极度乐观', cls: 'temp-hot', color: '#dc2626' };
    if (score >= 60) return { label: '偏乐观', cls: 'temp-warm', color: '#ea580c' };
    if (score >= 40) return { label: '中性', cls: 'temp-neutral', color: '#0f766e' };
    if (score >= 20) return { label: '偏恐慌', cls: 'temp-cool', color: '#0284c7' };
    return { label: '极度恐慌', cls: 'temp-cold', color: '#1d4ed8' };
  };

  const fmtScore = (v) => (isNum(v) ? v.toFixed(2) : '—');
  const fmtSigned = (v, suffix = '') => {
    if (!isNum(v)) return '—';
    const n = Math.abs(v) < 1e-9 ? 0 : v;
    return `${n >= 0 ? '+' : ''}${n.toFixed(2)}${suffix}`;
  };
  const fmtPct = (v, digits = 1) => (isNum(v) ? `${(v * 100).toFixed(digits)}%` : '—');
  const fmtInt = (v) => (isNum(v) ? Math.round(v).toLocaleString('en-US') : '—');
  const fmtZhCount = (v) => {
    if (!isNum(v)) return '—';
    const n = Number(v);
    if (Math.abs(n) >= 1e12) return `${(n / 1e12).toFixed(2).replace(/\.?0+$/, '')}万亿`;
    if (Math.abs(n) >= 1e8) return `${(n / 1e8).toFixed(2).replace(/\.?0+$/, '')}亿`;
    if (Math.abs(n) >= 1e4) return `${(n / 1e4).toFixed(1).replace(/\.?0+$/, '')}万`;
    return Math.round(n).toLocaleString('en-US');
  };

  const sectorTagHtml = (secCode) => {
    const code = secCode === null || secCode === undefined ? '' : String(secCode).trim();
    if (code === 'BROAD_MARKET') return '<span class="micro-tag is-broad">大盘宽基</span>';
    if (Object.prototype.hasOwnProperty.call(SECTOR_LABELS, code)) {
      return `<span class="micro-tag is-sector">${esc(SECTOR_LABELS[code])}</span>`;
    }
    return '<span class="micro-tag is-unclassified">其他/未归类</span>';
  };

  const renderDirectionBar = (breakdown, showSampleBadge) => {
    if (!breakdown || typeof breakdown !== 'object') return '';
    const scored = breakdown.scored_count;
    if (!isNum(scored) || Math.round(scored) <= 0) return '';
    const rBull = breakdown.bullish_ratio;
    const rNeut = breakdown.neutral_ratio;
    const rBear = breakdown.bearish_ratio;
    if (!isNum(rBull) || !isNum(rNeut) || !isNum(rBear)) return '';
    const b = Math.max(0, Math.min(1, rBull));
    const n = Math.max(0, Math.min(1, rNeut));
    const s = Math.max(0, Math.min(1, rBear));
    const total = b + n + s;
    if (total <= 0) return '';
    const wb = (b / total) * 100;
    const wn = (n / total) * 100;
    const ws = (s / total) * 100;
    const scoredInt = Math.round(scored);
    const lowWarn = showSampleBadge && scoredInt < 15
      ? '<span class="dir-sample-warn">样本偏少</span>'
      : '';
    const segs = [];
    if (wb > 0) segs.push(`<span class="dir-seg is-bull" style="width:${wb.toFixed(2)}%"></span>`);
    if (wn > 0) segs.push(`<span class="dir-seg is-neut" style="width:${wn.toFixed(2)}%"></span>`);
    if (ws > 0) segs.push(`<span class="dir-seg is-bear" style="width:${ws.toFixed(2)}%"></span>`);
    return `
      <div class="dir-bar-wrap">
        <div class="dir-bar-head">
          <span class="dir-bar-label">日频多空分布</span>
          <span class="dir-sample-meta"><span class="dir-sample-n tabular">${scoredInt.toLocaleString('en-US')} 帖</span>${lowWarn}</span>
        </div>
        <div class="dir-bar-track" role="img" aria-label="看多 ${Math.round(b * 100)}%、中性 ${Math.round(n * 100)}%、看空 ${Math.round(s * 100)}%">
          ${segs.join('')}
        </div>
        <div class="dir-bar-readout">
          <span class="dir-stat is-bull"><i class="dir-dot"></i>看多 <strong>${Math.round(b * 100)}%</strong></span>
          <span class="dir-sep">·</span>
          <span class="dir-stat is-neut"><i class="dir-dot"></i>中性 <strong>${Math.round(n * 100)}%</strong></span>
          <span class="dir-sep">·</span>
          <span class="dir-stat is-bear"><i class="dir-dot"></i>看空 <strong>${Math.round(s * 100)}%</strong></span>
        </div>
      </div>
    `;
  };

  const fmtZhNetAmount = (value) => {
    if (!isNum(value)) return '';
    if (Math.abs(value) < 1) return '净买 0元';
    const prefix = value > 0 ? '净买' : '净卖';
    const mag = Math.abs(value);
    if (mag >= 1e8) return `${prefix} ${(mag / 1e8).toFixed(2)}亿`;
    if (mag >= 1e5) return `${prefix} ${Math.round(mag / 1e4).toLocaleString('en-US')}万`;
    if (mag >= 1e4) return `${prefix} ${(mag / 1e4).toFixed(1)}万`;
    return `${prefix} ${Math.round(mag).toLocaleString('en-US')}元`;
  };

  const formatDragonTigerDisplay = (dt) => {
    if (!dt || typeof dt !== 'object') return null;
    const appearances = isNum(dt.appearances) ? Math.round(dt.appearances) : 0;
    if (appearances <= 0) return null;
    const onLatest = Boolean(dt.on_latest_day);
    const hasOrg = Boolean(dt.has_org);
    const hasHot = Boolean(dt.has_hot_money);
    const latestDate = typeof dt.latest_date === 'string' ? dt.latest_date.trim() : '';
    const limitReason = typeof dt.limit_reason === 'string' ? dt.limit_reason.trim() : '';

    let badgeText = '';
    let badgeTone = 'recent';
    if (onLatest) {
      if (hasOrg && hasHot) badgeText = '今日龙虎榜·机构+游资';
      else if (hasOrg) badgeText = '今日龙虎榜·机构';
      else if (hasHot) badgeText = '今日龙虎榜·游资';
      else badgeText = '今日龙虎榜';
      badgeTone = 'today';
    } else {
      badgeText = appearances >= 2 ? `5日龙虎榜×${appearances}` : '5日龙虎榜';
      badgeTone = 'recent';
    }

    const parts = [];
    if (latestDate) parts.push(`最近上榜 ${latestDate}`);
    if (appearances >= 2) parts.push(`近5日 ${appearances} 次`);
    if (hasOrg && isNum(dt.org_net_value)) parts.push(`机构${fmtZhNetAmount(dt.org_net_value)}`);
    if (hasHot && isNum(dt.hot_money_net_value)) parts.push(`游资${fmtZhNetAmount(dt.hot_money_net_value)}`);
    const detailText = parts.join(' · ');
    const tipParts = [...parts];
    if (limitReason) tipParts.push(`原因：${limitReason}`);
    return {
      badgeText,
      badgeTone,
      detailText,
      tooltipText: tipParts.join('｜') || badgeText,
    };
  };

  const consensusNameHtml = (item) => {
    const code = String(item.display_code || item.ticker || '').trim();
    const name = String(item.name || '').trim();
    const parts = [];
    if (name && name !== code) {
      parts.push(`<span class="consensus-name">${esc(name)}</span><span class="consensus-code tabular">${esc(code)}</span>`);
    } else {
      parts.push(`<span class="consensus-name tabular">${esc(code || name)}</span>`);
    }
    const industry = typeof item.industry === 'string' ? item.industry.trim() : '';
    if (industry) {
      parts.push(`<span class="industry-badge">${esc(industry)}</span>`);
    }
    const dtInfo = formatDragonTigerDisplay(item.dragon_tiger);
    if (dtInfo) {
      parts.push(`<span class="dt-badge is-${esc(dtInfo.badgeTone)}" title="${esc(dtInfo.tooltipText)}">${esc(dtInfo.badgeText)}</span>`);
    }
    return parts.join('');
  };

  const consensusDtMetaHtml = (item) => {
    const dtInfo = formatDragonTigerDisplay(item.dragon_tiger);
    if (!dtInfo || !dtInfo.detailText) return '';
    return `<div class="consensus-dt-meta tabular">${esc(dtInfo.detailText)}</div>`;
  };

  const consensusRatioText = (item, side) => {
    if (typeof item.ratio_display === 'string' && item.ratio_display.trim()) {
      return item.ratio_display.trim();
    }
    const r = side === 'bull' ? item.bull_ratio : item.bear_ratio;
    if (!isNum(r)) return '—';
    return r > 0.95 ? '> 95%' : `${Math.round(r * 100)}%`;
  };

  const renderConsensusRow = (item, rank, side) => {
    const rankCls = rank <= 3 ? 'consensus-rank is-top' : 'consensus-rank';
    const reason = typeof item.reason === 'string' ? item.reason.trim() : '';
    const dtMetaHtml = consensusDtMetaHtml(item);
    const reasonHtml = reason ? `<div class="consensus-reason">${esc(reason)}</div>` : '';
    return `
      <li class="consensus-item is-${side}">
        <div class="consensus-item-top">
          <div class="consensus-item-left">
            <span class="${rankCls} tabular">${rank}</span>
            <div class="consensus-name-wrap">${consensusNameHtml(item)}</div>
          </div>
          <div class="consensus-stat">
            <span class="consensus-ratio tabular">${esc(consensusRatioText(item, side))}</span>
            <span class="consensus-n tabular">${fmtInt(item.directional_count)} 帖</span>
          </div>
        </div>
        ${dtMetaHtml}
        ${reasonHtml}
      </li>
    `;
  };

  const renderContestedRow = (item) => {
    const bullPct = isNum(item.bull_pct) ? item.bull_pct : 50;
    const bearPct = isNum(item.bear_pct) ? item.bear_pct : Math.max(0, 100 - bullPct);
    const total = bullPct + bearPct;
    const wb = total > 0 ? (bullPct / total) * 100 : 50;
    const ws = Math.max(0, 100 - wb);
    const dtMetaHtml = consensusDtMetaHtml(item);
    return `
      <li class="contested-item">
        <div class="consensus-contested-head"><div class="consensus-name-wrap">${consensusNameHtml(item)}</div>${dtMetaHtml}</div>
        <div class="contested-right">
          <span class="contested-readout tabular"><span class="is-bull">${Math.round(bullPct)}% 多</span> / <span class="is-bear">${Math.round(bearPct)}% 空</span></span>
          <div class="contested-bar">
            <span class="contested-seg is-bull" style="width:${wb.toFixed(1)}%"></span>
            <span class="contested-seg is-bear" style="width:${ws.toFixed(1)}%"></span>
          </div>
        </div>
      </li>
    `;
  };

  const renderConsensusBlock = (snap) => {
    const footnote = '<p class="consensus-footnote">基于全市场社区观点与动态热股通道统计（独立于主情绪指数），按统计置信度排序，避免小样本虚高；占比仅反映社区样本共识，不构成投资建议。</p>';
    const raw = snap && snap.bull_bear_consensus;
    if (!raw || typeof raw !== 'object') {
      return `
        <div class="consensus-empty">
          <div class="consensus-empty-title">本期暂无达标多空共识标的（样本积累中）</div>
          <div class="consensus-empty-sub">该历史快照未包含近 5 日多空共识统计。</div>
        </div>
        ${footnote}
      `;
    }
    const bullTop = Array.isArray(raw.bullish_top) ? raw.bullish_top.slice(0, 10) : [];
    const bearTop = Array.isArray(raw.bearish_top) ? raw.bearish_top.slice(0, 10) : [];
    const contestedTop = Array.isArray(raw.contested_top) ? raw.contested_top.slice(0, 5) : [];
    const thresholdPct = Math.round((isNum(raw.consensus_threshold) ? raw.consensus_threshold : 0.6) * 100);
    const minPosts = isNum(raw.min_directional_posts) ? Math.round(raw.min_directional_posts) : 15;
    const winDays = isNum(raw.window_trading_days) ? Math.round(raw.window_trading_days) : 0;
    const bullQual = isNum(raw.bullish_qualified_count) ? Math.round(raw.bullish_qualified_count) : bullTop.length;
    const bearQual = isNum(raw.bearish_qualified_count) ? Math.round(raw.bearish_qualified_count) : bearTop.length;

    let rangeLabel = '滚动观察窗积累中';
    if (raw.window_start && raw.window_end) {
      const suffix = winDays > 0 && winDays < 5 ? `（${winDays} 个交易日）` : '';
      rangeLabel = `${raw.window_start} — ${raw.window_end}${suffix}`;
    } else if (winDays > 0) {
      rangeLabel = `近 ${winDays} 个交易日`;
    }

    const metaBar = `
      <div class="consensus-meta">
        <span class="micro-tag is-accent tabular">${esc(rangeLabel)}</span>
        <span class="micro-tag tabular">共识阈值 ≥ ${thresholdPct}%</span>
        <span class="micro-tag tabular">观点门槛 ≥ ${minPosts} 帖</span>
      </div>
    `;
    const transparency = `
      <div class="consensus-transparency tabular">
        近 5 日抽样有效帖 <strong>${fmtZhCount(raw.sampled_posts)}</strong> 篇 ·
        入模打分 <strong>${fmtZhCount(raw.scored_posts)}</strong> 篇 ·
        有效多空观点 <strong>${fmtZhCount(raw.directional_posts)}</strong> 篇
      </div>
    `;

    if (!bullTop.length && !bearTop.length && !contestedTop.length) {
      return `
        ${metaBar}
        <div class="consensus-empty">
          <div class="consensus-empty-title">本期暂无达标多空共识标的（样本积累中）</div>
          <div class="consensus-empty-sub">当前滚动窗口内尚无有效多空观点 ≥ ${minPosts} 帖的标的。</div>
        </div>
        ${transparency}
        ${footnote}
      `;
    }

    const bullBadge = bullQual > 10 ? 'TOP 10' : `${bullQual} 只达标`;
    const bullBody = bullTop.length
      ? `<ol class="consensus-list">${bullTop.map((item, i) => renderConsensusRow(item, i + 1, 'bull')).join('')}</ol>`
      : `<div class="consensus-col-empty">本期无 ≥${thresholdPct}% 集中看多标的</div>`;
    const bearBody = bearTop.length
      ? `<ol class="consensus-list">${bearTop.map((item, i) => renderConsensusRow(item, i + 1, 'bear')).join('')}</ol>`
      : `<div class="consensus-col-empty">本期无 ≥${thresholdPct}% 集中看空标的</div>`;
    const contestedListCls = contestedTop.length === 1 ? 'contested-list is-single' : 'contested-list';
    const contestedSection = contestedTop.length
      ? `
      <div class="consensus-col consensus-col-contested">
        <div class="consensus-col-head">
          <div class="consensus-col-title"><span class="consensus-dot is-contested"></span><span>热度高、分歧大</span><span class="consensus-col-en">High-Buzz Contested</span></div>
          <span class="consensus-count-pill is-contested">候选关注</span>
        </div>
        <ul class="${contestedListCls}">${contestedTop.map((item) => renderContestedRow(item)).join('')}</ul>
      </div>`
      : `
      <div class="consensus-col consensus-col-contested is-empty">
        <div class="consensus-col-head">
          <div class="consensus-col-title"><span class="consensus-dot is-contested"></span><span>热度高、分歧大</span><span class="consensus-col-en">High-Buzz Contested</span></div>
        </div>
        <span class="consensus-contested-empty-text">本期无高热度显著分歧标的</span>
      </div>`;

    return `
      ${metaBar}
      <div class="consensus-grid">
        <div class="consensus-col consensus-col-bull">
          <div class="consensus-col-head">
            <div class="consensus-col-title"><span class="consensus-dot is-bull"></span><span>集中看多</span><span class="consensus-col-en">Bullish Consensus</span></div>
            <span class="consensus-count-pill is-bull tabular">${esc(bullBadge)}</span>
          </div>
          ${bullBody}
        </div>
        <div class="consensus-col consensus-col-bear">
          <div class="consensus-col-head">
            <div class="consensus-col-title"><span class="consensus-dot is-bear"></span><span>集中看空</span><span class="consensus-col-en">Bearish Consensus</span></div>
            <span class="consensus-count-pill is-bear tabular">${bearQual} 只达标</span>
          </div>
          ${bearBody}
        </div>
      </div>
      ${contestedSection}
      ${transparency}
      ${footnote}
    `;
  };

  const fmtBeijingTime = (iso) => {
    if (!iso || typeof iso !== 'string') return '—';
    const ms = Date.parse(iso);
    if (!Number.isFinite(ms)) return iso.replace('T', ' ').slice(0, 16);
    const bj = new Date(ms + 8 * 3600 * 1000);
    const pad = (n) => String(n).padStart(2, '0');
    return `${bj.getUTCFullYear()}-${pad(bj.getUTCMonth() + 1)}-${pad(bj.getUTCDate())} ${pad(bj.getUTCHours())}:${pad(bj.getUTCMinutes())} 北京时间`;
  };

  const divergenceText = (textScore, anchorScore, isWeekend) => {
    if (isWeekend) return '周末休市无盘面锚校验，仅反映社媒讨论温度。';
    if (!isNum(textScore) && !isNum(anchorScore)) return '文本与盘面样本均不足，暂无法判断共振方向。';
    if (!isNum(textScore)) return '缺少有效社媒文本样本，当前仅见盘面锚读数。';
    if (!isNum(anchorScore)) return '缺少盘面锚行情，当前仅反映社交文本情绪。';
    const gap = textScore - anchorScore;
    if (gap >= 10) return `舆情高于盘面 +${gap.toFixed(1)} 分，呈现情绪偏热背离，需留意预期透支。`;
    if (gap <= -10) return `舆情低于盘面 ${gap.toFixed(1)} 分，情绪偏冷但盘面有韧性，关注反向修复。`;
    return `舆情与盘面差值 ${gap >= 0 ? '+' : ''}${gap.toFixed(1)} 分，二者基本共振一致。`;
  };

  const explainComposite = (snap) => {
    const isWeekend = snap.session === 'weekend';
    if (isWeekend) {
      return isNum(snap.text_emotion_index)
        ? `周末休市无盘面锚，暂不合成总分；社交文本极性 ${snap.text_emotion_index.toFixed(1)} 分（${tempBand(snap.text_emotion_index).label}）。`
        : '周末休市无盘面锚，且社媒有效样本不足。';
    }
    if (!isNum(snap.composite_score)) return '有效数据不足，暂未生成当日合成总分。';
    const b = tempBand(snap.composite_score);
    return `处于${b.label}区间（${snap.composite_score.toFixed(1)} 分）；${divergenceText(snap.text_emotion_index, snap.anchor_score, false)}`;
  };

  const explainTextPolarity = (snap) => {
    if (!isNum(snap.text_emotion_index)) return '当前窗口内社媒有效文本不足，暂无极性读数。';
    const b = tempBand(snap.text_emotion_index);
    const tail = isNum(snap.euphoria_ratio) && isNum(snap.panic_ratio)
      ? `狂热帖 ${fmtPct(snap.euphoria_ratio)}、恐慌帖 ${fmtPct(snap.panic_ratio)}。`
      : '极端情绪占比暂缺。';
    return `社媒讨论处于${b.label}区（${snap.text_emotion_index.toFixed(1)} 分），${tail}`;
  };

  const explainAnchor = (snap) => {
    if (snap.session === 'weekend') return '周末交易所休市，盘面锚暂停更新，待下个交易日收盘恢复。';
    if (!isNum(snap.anchor_score)) return '本日盘面锚行情未就绪或暂不可用。';
    const b = tempBand(snap.anchor_score);
    return `客观盘面处于${b.label}区（${snap.anchor_score.toFixed(1)} 分）；${divergenceText(snap.text_emotion_index, snap.anchor_score, false)}`;
  };

  const explainVolume = (snap) => {
    const z = snap.volume_zscore_20d;
    if (!isNum(z)) {
      const f = snap.volume_flag && FLAG_MAP[snap.volume_flag] ? FLAG_MAP[snap.volume_flag] : '历史基线累积中';
      return `${f}；本期共采集 ${fmtInt(snap.post_count)} 条有效帖。`;
    }
    if (z >= 1.5) return `声量显著放大（${fmtSigned(z, 'σ')}），资金与散户关注度急剧升温。`;
    if (z <= -1.0) return `声量明显冷清（${fmtSigned(z, 'σ')}），场内讨论活跃度低于近 20 日常态。`;
    return `讨论声量相对近 20 日均值波动平稳（${fmtSigned(z, 'σ')}），未出现异常放量或冰点。`;
  };

  const explainSector = (sec, isWeekend) => {
    const score = isWeekend ? sec.text_emotion_index : sec.composite_score;
    if (!isNum(score)) return isWeekend ? '周末休市且该风格社媒样本不足。' : '该风格当日有效数据不足，暂缺温度判断。';
    const b = tempBand(score);
    const prefix = isWeekend ? `周末社媒处于${b.label}区（${score.toFixed(1)} 分）` : `处于${b.label}区（${score.toFixed(1)} 分）`;
    return `${prefix}；${divergenceText(sec.text_emotion_index, sec.anchor_score, isWeekend)}`;
  };

  const gaugeHtml = (score, cls) => {
    if (!isNum(score)) {
      return '<div class="temp-gauge"><div class="temp-gauge-track" style="opacity:0.25"></div><div class="temp-gauge-scale"><span>0 冰点</span><span>50 中性</span><span>100 过热</span></div></div>';
    }
    const pct = Math.max(0, Math.min(100, score));
    return `<div class="temp-gauge ${cls}"><div class="temp-gauge-track"><span class="temp-gauge-marker" style="left:${pct.toFixed(1)}%"></span></div><div class="temp-gauge-scale"><span>0 冰点</span><span>50 中性</span><span>100 过热</span></div></div>`;
  };

  const scoringModeBadge = (mode) => {
    if (mode === 'DEEPSEEK') return '<span class="badge st-ok">DeepSeek 语义打分</span>';
    if (mode === 'DEGRADED_LEXICON') return '<span class="badge st-danger">词典降级告警 · DEGRADED_LEXICON</span>';
    if (mode === 'LEXICON') return '<span class="badge st-warn">双语词典打分 · LEXICON</span>';
    return '<span class="badge st-muted">未记录打分模式</span>';
  };

  const renderSnapshotForMarket = (marketKey, snapIndex) => {
    const mData = model.markets[marketKey];
    if (!mData || !Array.isArray(mData.snapshots) || !mData.snapshots.length) return;
    const idx = Math.max(0, Math.min(mData.snapshots.length - 1, snapIndex));
    const snap = mData.snapshots[idx];
    const mk = marketKey.toLowerCase();
    const isWeekend = snap.session === 'weekend';

    // 更新选择器与按钮
    const sel = document.getElementById(`select-snapshot-${mk}`);
    if (sel) sel.value = String(idx);
    const prevBtn = document.querySelector(`[data-snap-nav="${marketKey}"][data-dir="prev"]`);
    const nextBtn = document.querySelector(`[data-snap-nav="${marketKey}"][data-dir="next"]`);
    const latestBtn = document.querySelector(`[data-snap-nav="${marketKey}"][data-dir="latest"]`);
    if (prevBtn) prevBtn.disabled = idx >= mData.snapshots.length - 1;
    if (nextBtn) nextBtn.disabled = idx <= 0;
    if (latestBtn) latestBtn.disabled = idx <= 0;

    // 工具栏徽章
    const badgesEl = document.getElementById(`toolbar-badges-${mk}`);
    if (badgesEl) {
      const sessionBadge = isWeekend
        ? '<span class="micro-tag is-weekend">周末休市 · 无盘面锚</span>'
        : '<span class="micro-tag is-accent">交易日收盘快照</span>';
      badgesEl.innerHTML = `<span class="micro-tag tabular">${esc(snap.trading_date)}</span>${sessionBadge}${scoringModeBadge(snap.scoring_mode)}`;
    }

    // 要点与告警条
    const stripEl = document.getElementById(`takeaway-strip-${mk}`);
    if (stripEl) {
      const allFlags = Array.from(new Set([
        ...(snap.status_flags || []),
        ...(snap.divergence_flags || []),
        ...SECTOR_ORDER.flatMap((c) => ((snap.sectors && snap.sectors[c] && snap.sectors[c].divergence_flags) || [])),
      ]));
      const flagsHtml = allFlags.length
        ? `<div class="flag-row">${allFlags.map((code) => {
            const cls = DANGER_FLAGS.has(code) ? 'is-danger' : INFO_FLAGS.has(code) ? 'is-accent' : 'is-warn';
            return `<span class="micro-tag ${cls}">${esc(FLAG_MAP[code] || code)} <span class="code-pill">${esc(code)}</span></span>`;
          }).join('')}</div>`
        : '';
      const bulletsHtml = (snap.takeaways || []).map((t) => `<span>${esc(t)}</span>`).join('');
      const closeHint = isWeekend && mData.latest_close && isNum(mData.latest_close.composite_score)
        ? ` · 上一交易日收盘（${esc(mData.latest_close.trading_date)}）合成总分 ${mData.latest_close.composite_score.toFixed(2)}`
        : '';
      stripEl.innerHTML = `
        <div class="takeaway-meta">
          <span>观察截止：<strong>${esc(fmtBeijingTime(snap.cutoff_at))}</strong>${closeHint}</span>
          <span>有效帖数 <strong>${fmtInt(snap.post_count)}</strong> · 入模打分 <strong>${fmtInt(snap.scored_post_count)}</strong></span>
        </div>
        <div class="takeaway-bullets">${bulletsHtml || '<span>暂无当日文字要点。</span>'}</div>
        ${flagsHtml}
      `;
    }

    // 核心 4 卡
    const cardsEl = document.getElementById(`core-cards-${mk}`);
    if (cardsEl) {
      const compBand = isWeekend ? tempBand(null) : tempBand(snap.composite_score);
      const textBand = tempBand(snap.text_emotion_index);
      const anchorBand = isWeekend ? tempBand(null) : tempBand(snap.anchor_score);
      const volZ = snap.volume_zscore_20d;
      const volState = !isNum(volZ)
        ? { label: snap.volume_flag === 'WARMUP' ? '预热期' : '暂无', cls: 'st-muted' }
        : volZ >= 1.5
          ? { label: '显著放量', cls: 'temp-warm' }
          : volZ <= -1.0
            ? { label: '讨论冷清', cls: 'temp-cool' }
            : { label: '声量平稳', cls: 'temp-neutral' };

      const closeRefFact = isWeekend && mData.latest_close && isNum(mData.latest_close.composite_score)
        ? `<span>上一收盘（${esc(mData.latest_close.trading_date)}）：${mData.latest_close.composite_score.toFixed(2)} 分</span>`
        : (idx === 0 && !isWeekend && mData.deltas && isNum(mData.deltas.composite_delta)
          ? `<span>较前日（${esc(mData.deltas.prev_date || '')}）：${fmtSigned(mData.deltas.composite_delta, ' 分')}</span>`
          : `<span>日期：${esc(snap.trading_date)}</span>`);

      const compDisplay = isWeekend ? '休市暂停' : fmtScore(snap.composite_score);
      const compUnit = isWeekend || !isNum(snap.composite_score) ? '' : '<span class="kpi-unit">/ 100</span>';
      const anchorDisplay = isWeekend ? '休市暂停' : fmtScore(snap.anchor_score);
      const anchorUnit = isWeekend || !isNum(snap.anchor_score) ? '' : '<span class="kpi-unit">/ 100</span>';
      const anchorStatusObj = PLATFORM_STATUS_MAP[(snap.anchor_audit && snap.anchor_audit.status) || ''] || { label: isWeekend ? '周末休市' : anchorBand.label, cls: anchorBand.cls };

      cardsEl.innerHTML = `
        <article class="kpi-card ${isWeekend ? 'st-info' : compBand.cls}">
          <div class="kpi-card-body">
            <div class="kpi-head">
              <div class="kpi-titles"><h3>大盘合成总分</h3><div class="kpi-en">Composite Score</div></div>
              <span class="badge">${esc(isWeekend ? '周末休市' : compBand.label)}</span>
            </div>
            <div class="kpi-value">${compDisplay}${compUnit}</div>
            ${gaugeHtml(isWeekend ? null : snap.composite_score, compBand.cls)}
            <div class="kpi-facts">${closeRefFact}</div>
          </div>
          <div class="explainer ${isWeekend ? 'st-info' : compBand.cls}">
            <p><span class="exp-tag exp-tag-what">看什么</span><span class="exp-text">融合社媒文本极性与客观盘面锚的 0–100 综合温度指标。</span></p>
            <p><span class="exp-tag exp-tag-now">当前</span><span class="exp-text">${esc(explainComposite(snap))}</span></p>
          </div>
        </article>

        <article class="kpi-card ${textBand.cls}">
          <div class="kpi-card-body">
            <div class="kpi-head">
              <div class="kpi-titles"><h3>社交文本极性</h3><div class="kpi-en">Text Polarity</div></div>
              <span class="badge">${esc(textBand.label)}</span>
            </div>
            <div class="kpi-value">${fmtScore(snap.text_emotion_index)}${isNum(snap.text_emotion_index) ? '<span class="kpi-unit">/ 100</span>' : ''}</div>
            ${gaugeHtml(snap.text_emotion_index, textBand.cls)}
            <div class="kpi-facts">
              <span>狂热帖 ${fmtPct(snap.euphoria_ratio)}</span>
              <span>恐慌帖 ${fmtPct(snap.panic_ratio)}</span>
            </div>
            ${renderDirectionBar(snap.direction_breakdown, false)}
          </div>
          <div class="explainer ${textBand.cls}">
            <p><span class="exp-tag exp-tag-what">看什么</span><span class="exp-text">各平台加权语义情绪分，直接反映市场参与者的主观冷热。</span></p>
            <p><span class="exp-tag exp-tag-now">当前</span><span class="exp-text">${esc(explainTextPolarity(snap))}</span></p>
          </div>
        </article>

        <article class="kpi-card ${isWeekend ? 'st-info' : anchorBand.cls}">
          <div class="kpi-card-body">
            <div class="kpi-head">
              <div class="kpi-titles"><h3>客观盘面锚</h3><div class="kpi-en">Market Anchor</div></div>
              <span class="badge">${esc(isWeekend ? '周末休市' : (isNum(snap.anchor_score) ? anchorBand.label : anchorStatusObj.label))}</span>
            </div>
            <div class="kpi-value">${anchorDisplay}${anchorUnit}</div>
            ${gaugeHtml(isWeekend ? null : snap.anchor_score, anchorBand.cls)}
            <div class="kpi-desc">${esc(snap.anchor_desc_zh || '')}</div>
          </div>
          <div class="explainer ${isWeekend ? 'st-info' : anchorBand.cls}">
            <p><span class="exp-tag exp-tag-what">看什么</span><span class="exp-text">基于指数涨跌、波动率与风格强弱的客观行情温度锚点。</span></p>
            <p><span class="exp-tag exp-tag-now">当前</span><span class="exp-text">${esc(explainAnchor(snap))}</span></p>
          </div>
        </article>

        <article class="kpi-card ${volState.cls}">
          <div class="kpi-card-body">
            <div class="kpi-head">
              <div class="kpi-titles"><h3>讨论声量偏离</h3><div class="kpi-en">Volume Z-Score 20D</div></div>
              <span class="badge">${esc(volState.label)}</span>
            </div>
            <div class="kpi-value">${isNum(volZ) ? fmtSigned(volZ, 'σ') : '—'}</div>
            <div class="kpi-facts">
              <span>有效帖 ${fmtInt(snap.post_count)} 条</span>
              <span>20 日基线 ${fmtInt(snap.volume_baseline_days)} 天</span>
            </div>
            <div class="kpi-desc">Z ≥ +1.5 为放量升温，Z ≤ -1.0 为讨论冰点。</div>
          </div>
          <div class="explainer ${volState.cls}">
            <p><span class="exp-tag exp-tag-what">看什么</span><span class="exp-text">当日有效帖数相对近 20 个交易日均值的标准差偏离度。</span></p>
            <p><span class="exp-tag exp-tag-now">当前</span><span class="exp-text">${esc(explainVolume(snap))}</span></p>
          </div>
        </article>
      `;
    }

    // 四大风格卡
    const secEl = document.getElementById(`sectors-grid-${mk}`);
    if (secEl) {
      const sectors = snap.sectors || {};
      secEl.innerHTML = SECTOR_ORDER.map((code) => {
        const sec = sectors[code] || {};
        const primaryScore = isWeekend ? sec.text_emotion_index : sec.composite_score;
        const b = tempBand(primaryScore);
        const divFlags = (sec.divergence_flags || []).map((f) => {
          const fcls = DANGER_FLAGS.has(f) ? 'is-danger' : 'is-warn';
          return `<span class="micro-tag ${fcls}">${esc(FLAG_MAP[f] || f)}</span>`;
        }).join('');
        const topItems = Array.isArray(sec.top_tickers) ? sec.top_tickers.filter((t) => t && typeof t === 'object').slice(0, 5) : [];
        const tickers = topItems.length
          ? topItems.map((t) => {
              const tName = String(t.name || t.symbol || '').trim();
              const tInd = typeof t.industry === 'string' ? t.industry.trim() : '';
              const tCnt = isNum(t.post_count) ? `近5日 ${Math.round(t.post_count)} 帖` : '';
              const tip = [tInd, tCnt].filter(Boolean).join(' · ');
              const tipAttr = tip ? ` title="${esc(tip)}"` : '';
              return `<span class="ticker-pill"${tipAttr}>${esc(tName)}</span>`;
            }).join('')
          : '<span class="sector-tickers-empty">近期热议样本累积中</span>';
        return `
          <article class="sector-card ${b.cls}">
            <div class="sector-body">
              <div class="sector-head">
                <div class="sector-titles">
                  <h3>${esc(sec.name_zh || SECTOR_LABELS[code])}</h3>
                  <div class="sector-en">${esc(sec.name_en || code)}</div>
                </div>
                <div class="sector-badges">
                  <span class="badge">${esc(b.label)}</span>
                  ${divFlags}
                </div>
              </div>
              <div class="sector-score-line">
                <div>
                  <span class="sector-score-num">${fmtScore(primaryScore)}</span>
                  <span class="kpi-unit">${isWeekend ? '社交文本极性' : '/ 100 合成总分'}</span>
                </div>
                <span class="micro-tag">锚点：${esc(sec.anchor_zh || '—')}</span>
              </div>
              ${gaugeHtml(primaryScore, b.cls)}
              <div class="sector-metrics">
                <div class="sector-metric-cell"><div class="sector-metric-k">合成总分</div><div class="sector-metric-v">${isWeekend ? '休市' : fmtScore(sec.composite_score)}</div></div>
                <div class="sector-metric-cell"><div class="sector-metric-k">文本极性</div><div class="sector-metric-v">${fmtScore(sec.text_emotion_index)}</div></div>
                <div class="sector-metric-cell"><div class="sector-metric-k">盘面锚</div><div class="sector-metric-v">${isWeekend ? '休市' : fmtScore(sec.anchor_score)}</div></div>
                <div class="sector-metric-cell"><div class="sector-metric-k">20日声量 Z</div><div class="sector-metric-v">${isNum(sec.volume_zscore_20d) ? fmtSigned(sec.volume_zscore_20d, 'σ') : '—'}</div></div>
                <div class="sector-metric-cell"><div class="sector-metric-k">有效帖数</div><div class="sector-metric-v">${fmtInt(sec.post_count)}</div></div>
                <div class="sector-metric-cell"><div class="sector-metric-k">狂热 / 恐慌</div><div class="sector-metric-v">${fmtPct(sec.euphoria_ratio, 0)} / ${fmtPct(sec.panic_ratio, 0)}</div></div>
              </div>
              ${renderDirectionBar(sec.direction_breakdown, true)}
              <div class="sector-tickers"><span>近期热议标的：</span>${tickers}</div>
            </div>
            <div class="explainer ${b.cls}">
              <p><span class="exp-tag exp-tag-what">看什么</span><span class="exp-text">覆盖：${esc(sec.scope_zh || '—')}。</span></p>
              <p><span class="exp-tag exp-tag-now">当前</span><span class="exp-text">${esc(explainSector(sec, isWeekend))}</span></p>
            </div>
          </article>
        `;
      }).join('');
    }

    // 近 5 日情绪多空共识榜（US / CN 对称）
    const consensusEl = document.getElementById(`consensus-wrap-${mk}`);
    if (consensusEl) {
      consensusEl.innerHTML = renderConsensusBlock(snap);
    }

    // 平台权重表 + 盘面锚明细条
    const platEl = document.getElementById(`platforms-wrap-${mk}`);
    if (platEl) {
      const rows = (snap.platforms || []).map((p) => {
        const st = PLATFORM_STATUS_MAP[p.status] || { label: p.status || '未知', cls: 'st-muted' };
        return `
          <tr>
            <td data-label="平台"><div class="td-val"><span class="td-title">${esc(p.name_zh || p.platform)}</span><span class="td-sub">${esc(p.desc_zh || p.platform)}</span></div></td>
            <td data-label="状态"><div class="td-val"><span class="badge ${st.cls}">${esc(st.label)}</span></div></td>
            <td data-label="有效权重" class="num"><div class="td-val">${fmtPct(p.effective_weight)}</div></td>
            <td data-label="解析帖数" class="num"><div class="td-val">${fmtInt(p.parsed_posts)}</div></td>
            <td data-label="载入批次" class="num"><div class="td-val">${fmtInt(p.batches_loaded)}</div></td>
            <td data-label="异常行数" class="num"><div class="td-val">${fmtInt(p.invalid_rows)}</div></td>
          </tr>
        `;
      }).join('');
      const anchorAudit = snap.anchor_audit || {};
      const obsList = (anchorAudit.eligible_observations || []).map((sym) => {
        const zh = (ANCHOR_NAMES[marketKey] && ANCHOR_NAMES[marketKey][sym]) || sym;
        return `<span class="ticker-pill">${esc(zh)}</span>`;
      }).join('') || '<span class="td-sub">无有效观测标的</span>';
      const vixText = marketKey === 'US' && anchorAudit.vix_source
        ? `<span>VIX 来源：<strong>${esc(anchorAudit.vix_source.toUpperCase())}</strong></span>`
        : '';
      const calEntries = Object.entries(snap.platform_calibrations || {}).map(([code, cal]) => {
        if (!cal || typeof cal !== 'object') return '';
        const name = code === 'bluesky' ? 'Bluesky' : code;
        const win = fmtInt(cal.window_days);
        const rawP = isNum(cal.raw_polarity) ? `${cal.raw_polarity >= 0 ? '+' : ''}${cal.raw_polarity.toFixed(3)}` : '—';
        if (cal.status === 'CALIBRATED') {
          const calP = isNum(cal.calibrated_polarity) ? `${cal.calibrated_polarity >= 0 ? '+' : ''}${cal.calibrated_polarity.toFixed(3)}` : '—';
          const off = fmtSigned(cal.offset_points, ' 分');
          return `<span class="micro-tag is-accent">${esc(name)} 20日 PIT 校零：已校零（基线 ${win} 日，偏移 ${off}，原始 ${rawP} → 校零 ${calP}）</span>`;
        }
        if (cal.status === 'WARMUP_EXCLUDED') {
          return `<span class="micro-tag is-warn">${esc(name)} 20日 PIT 校零：冷启动剔除（基线 ${win}/5 日，原始 ${rawP}）</span>`;
        }
        return '';
      }).filter(Boolean).join('');
      const calStrip = calEntries
        ? `<div class="anchor-inline-strip"><div><strong>平台校零审计：</strong><span class="pill-list" style="display:inline-flex;margin-left:6px">${calEntries}</span></div></div>`
        : '';
      platEl.innerHTML = `
        <div class="table-wrap">
          <table class="table">
            <thead><tr><th>来源平台</th><th>校验状态</th><th class="num">有效权重</th><th class="num">解析帖数</th><th class="num">载入批次</th><th class="num">异常行数</th></tr></thead>
            <tbody>${rows || '<tr><td colspan="6" class="empty-row">当前快照暂无平台采集明细。</td></tr>'}</tbody>
          </table>
        </div>
        ${calStrip}
        <div class="anchor-inline-strip">
          <div><strong>盘面锚有效观测：</strong><span class="pill-list" style="display:inline-flex;margin-left:6px">${obsList}</span></div>
          <div>${vixText} <span>载入批次：<strong>${fmtInt(anchorAudit.batches_loaded)}</strong></span></div>
        </div>
      `;
    }

    // 美股专属 ApeWisdom Top 15
    if (marketKey === 'US') {
      const apeEl = document.getElementById('apewisdom-wrap-us');
      if (apeEl) {
        const list = snap.apewisdom_top || [];
        const rows = list.map((item) => {
          const rankDelta = isNum(item.rank_24h_ago) && isNum(item.rank) ? item.rank_24h_ago - item.rank : null;
          const rankNote = isNum(rankDelta) && rankDelta !== 0
            ? `<span class="td-sub">${rankDelta > 0 ? `▲ +${rankDelta}` : `▼ ${rankDelta}`} (24h)</span>`
            : '';
          const secTag = sectorTagHtml(item.sector);
          const chg = isNum(item.mentions_change_24h)
            ? `<span class="td-sub">${fmtSigned(item.mentions_change_24h * 100, '%')}</span>`
            : '';
          const subName = item.name_zh ? `${item.name_zh} · ${item.name}` : item.name;
          return `
            <tr>
              <td data-label="排名" class="num"><div class="td-val"><span class="td-title">#${fmtInt(item.rank)}</span>${rankNote}</div></td>
              <td data-label="标的"><div class="td-val"><span class="td-title">${esc(item.ticker)}</span><span class="td-sub">${esc(subName)}</span></div></td>
              <td data-label="风格归属"><div class="td-val">${secTag}</div></td>
              <td data-label="提及次数" class="num"><div class="td-val"><span class="td-title">${fmtInt(item.mentions)}</span>${chg}</div></td>
              <td data-label="点赞数" class="num"><div class="td-val">${fmtInt(item.upvotes)}</div></td>
            </tr>
          `;
        }).join('');
        apeEl.innerHTML = `
          <div class="table-wrap">
            <table class="table">
              <thead><tr><th class="num">排名</th><th>标的代码与名称</th><th>风格归属</th><th class="num">24h 提及</th><th class="num">点赞数</th></tr></thead>
              <tbody>${rows || '<tr><td colspan="5" class="empty-row">当前快照暂无 ApeWisdom Reddit 热议榜单数据。</td></tr>'}</tbody>
            </table>
          </div>
        `;
      }
    }

    // 同步将该市场三张历史图锁定到对应日期
    const chartIds = [`chart-${mk}-tracks`, `chart-${mk}-volume`, `chart-${mk}-sectors`];
    for (const cid of chartIds) {
      const st = chartStates.get(cid);
      if (!st) continue;
      const targetIdx = findIndexOnOrBeforeDay(st, snap.trading_date);
      pinChart(cid, targetIdx, { syncGroup: false, ensureVisible: true });
    }
  };

  // ==================== Plotly 图表引擎 ====================
  const plots = new Map();
  const chartStates = new Map();
  const chartSpecs = new Map();

  const buildOverviewSpec = () => {
    const usS = (model.markets.US && model.markets.US.series) || {};
    const cnS = (model.markets.CN && model.markets.CN.series) || {};
    const usDates = Array.isArray(usS.dates) ? usS.dates : [];
    const cnDates = Array.isArray(cnS.dates) ? cnS.dates : [];
    const union = Array.from(new Set([...usDates, ...cnDates])).sort();
    if (!union.length) return null;
    const usMap = new Map(usDates.map((d, i) => [d, usS.composite_score ? usS.composite_score[i] : null]));
    const cnMap = new Map(cnDates.map((d, i) => [d, cnS.composite_score ? cnS.composite_score[i] : null]));
    const usY = union.map((d) => (isNum(usMap.get(d)) ? usMap.get(d) : null));
    const cnY = union.map((d) => (isNum(cnMap.get(d)) ? cnMap.get(d) : null));
    if (!usY.some(isNum) && !cnY.some(isNum)) return null;
    return {
      group: 'overview',
      data: [
        {
          type: 'scatter', mode: 'lines+markers', name: '美股合成总分', x: union, y: usY,
          connectgaps: false, line: { color: '#1d4ed8', width: 2.4 },
          marker: { size: union.length <= 20 ? 5 : 3, color: '#1d4ed8' },
          hoverinfo: 'skip', meta: { unit: '分' },
        },
        {
          type: 'scatter', mode: 'lines+markers', name: 'A 股合成总分', x: union, y: cnY,
          connectgaps: false, line: { color: '#ea580c', width: 2.4 },
          marker: { size: union.length <= 20 ? 5 : 3, color: '#ea580c' },
          hoverinfo: 'skip', meta: { unit: '分' },
        },
      ],
      layout: {
        paper_bgcolor: '#ffffff', plot_bgcolor: '#ffffff',
        font: { family: 'system-ui, -apple-system, sans-serif', color: '#334155', size: 11 },
        margin: { l: 48, r: 18, t: 36, b: 40 },
        showlegend: true,
        legend: { orientation: 'h', x: 0, y: 1.06, xanchor: 'left', yanchor: 'bottom', font: { size: 11 } },
        xaxis: { type: 'date', showgrid: true, gridcolor: '#f1f5f9', linecolor: '#cbd5e1', tickformat: '%m-%d', fixedrange: true },
        yaxis: { title: { text: '情绪分', standoff: 6 }, range: [0, 100], dtick: 20, showgrid: true, gridcolor: '#f1f5f9', linecolor: '#cbd5e1', fixedrange: true },
        shapes: [
          { type: 'rect', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: 80, y1: 100, fillcolor: 'rgba(220,38,38,0.045)', line: { width: 0 }, layer: 'below' },
          { type: 'rect', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: 40, y1: 60, fillcolor: 'rgba(15,118,110,0.045)', line: { width: 0 }, layer: 'below' },
          { type: 'rect', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: 0, y1: 20, fillcolor: 'rgba(29,78,216,0.045)', line: { width: 0 }, layer: 'below' },
          { type: 'line', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: 80, y1: 80, line: { color: '#dc2626', width: 1.1, dash: 'dash' } },
          { type: 'line', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: 20, y1: 20, line: { color: '#1d4ed8', width: 1.1, dash: 'dash' } },
        ],
      },
    };
  };

  const buildMarketSpecs = (marketKey) => {
    const m = model.markets[marketKey];
    const s = (m && m.series) || {};
    const dates = Array.isArray(s.dates) ? s.dates : [];
    const mk = marketKey.toLowerCase();
    const baseShapes100 = [
      { type: 'rect', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: 80, y1: 100, fillcolor: 'rgba(220,38,38,0.045)', line: { width: 0 }, layer: 'below' },
      { type: 'rect', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: 40, y1: 60, fillcolor: 'rgba(15,118,110,0.04)', line: { width: 0 }, layer: 'below' },
      { type: 'rect', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: 0, y1: 20, fillcolor: 'rgba(29,78,216,0.045)', line: { width: 0 }, layer: 'below' },
      { type: 'line', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: 80, y1: 80, line: { color: '#dc2626', width: 1.1, dash: 'dash' } },
      { type: 'line', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: 20, y1: 20, line: { color: '#1d4ed8', width: 1.1, dash: 'dash' } },
    ];
    if (!dates.length) return;

    // 1) 三轨历史走势
    const comp = s.composite_score || [];
    const txt = s.text_emotion_index || [];
    const anc = s.anchor_score || [];
    if (comp.some(isNum) || txt.some(isNum) || anc.some(isNum)) {
      chartSpecs.set(`chart-${mk}-tracks`, {
        group: mk,
        data: [
          {
            type: 'scatter', mode: 'lines+markers', name: '合成总分', x: dates, y: comp,
            connectgaps: false, line: { color: '#0f172a', width: 2.5 },
            marker: { size: dates.length <= 20 ? 5 : 3, color: '#0f172a' },
            hoverinfo: 'skip', meta: { unit: '分' },
          },
          {
            type: 'scatter', mode: 'lines+markers', name: '社交文本极性', x: dates, y: txt,
            connectgaps: false, line: { color: '#ea580c', width: 1.9 },
            marker: { size: dates.length <= 20 ? 4.5 : 2.5, color: '#ea580c' },
            hoverinfo: 'skip', meta: { unit: '分' },
          },
          {
            type: 'scatter', mode: 'lines+markers', name: '客观盘面锚', x: dates, y: anc,
            connectgaps: false, line: { color: '#0f766e', width: 1.9, dash: 'dot' },
            marker: { size: dates.length <= 20 ? 4.5 : 2.5, color: '#0f766e' },
            hoverinfo: 'skip', meta: { unit: '分' },
          },
        ],
        layout: {
          paper_bgcolor: '#ffffff', plot_bgcolor: '#ffffff',
          font: { family: 'system-ui, -apple-system, sans-serif', color: '#334155', size: 11 },
          margin: { l: 48, r: 18, t: 38, b: 40 },
          showlegend: true,
          legend: { orientation: 'h', x: 0, y: 1.06, xanchor: 'left', yanchor: 'bottom', font: { size: 11 } },
          xaxis: { type: 'date', showgrid: true, gridcolor: '#f1f5f9', linecolor: '#cbd5e1', tickformat: '%m-%d', fixedrange: true },
          yaxis: { title: { text: '情绪分', standoff: 6 }, range: [0, 100], dtick: 20, showgrid: true, gridcolor: '#f1f5f9', linecolor: '#cbd5e1', fixedrange: true },
          shapes: baseShapes100,
        },
      });
    }

    // 2) 声量 Z-Score（左轴）+ 狂热/恐慌占比（右轴 yaxis2）
    const vol = s.volume_zscore_20d || [];
    const euph = (s.euphoria_ratio || []).map((v) => (isNum(v) ? Number((v * 100).toFixed(2)) : null));
    const panic = (s.panic_ratio || []).map((v) => (isNum(v) ? Number((v * 100).toFixed(2)) : null));
    if (vol.some(isNum) || euph.some(isNum) || panic.some(isNum)) {
      chartSpecs.set(`chart-${mk}-volume`, {
        group: mk,
        data: [
          {
            type: 'scatter', mode: 'lines+markers', name: '20日声量 Z', x: dates, y: vol,
            yaxis: 'y', connectgaps: false, fill: 'tozeroy', fillcolor: 'rgba(15,118,110,0.08)',
            line: { color: '#0f766e', width: 2.2 },
            marker: { size: dates.length <= 20 ? 5 : 3, color: '#0f766e' },
            hoverinfo: 'skip', meta: { unit: 'σ' },
          },
          {
            type: 'scatter', mode: 'lines+markers', name: '狂热帖占比', x: dates, y: euph,
            yaxis: 'y2', connectgaps: false,
            line: { color: '#dc2626', width: 1.8 },
            marker: { size: dates.length <= 20 ? 4.5 : 2.5, color: '#dc2626' },
            hoverinfo: 'skip', meta: { unit: '%' },
          },
          {
            type: 'scatter', mode: 'lines+markers', name: '恐慌帖占比', x: dates, y: panic,
            yaxis: 'y2', connectgaps: false,
            line: { color: '#1d4ed8', width: 1.8 },
            marker: { size: dates.length <= 20 ? 4.5 : 2.5, color: '#1d4ed8' },
            hoverinfo: 'skip', meta: { unit: '%' },
          },
        ],
        layout: {
          paper_bgcolor: '#ffffff', plot_bgcolor: '#ffffff',
          font: { family: 'system-ui, -apple-system, sans-serif', color: '#334155', size: 11 },
          margin: { l: 50, r: 54, t: 38, b: 40 },
          showlegend: true,
          legend: { orientation: 'h', x: 0, y: 1.06, xanchor: 'left', yanchor: 'bottom', font: { size: 11 } },
          xaxis: { type: 'date', showgrid: true, gridcolor: '#f1f5f9', linecolor: '#cbd5e1', tickformat: '%m-%d', fixedrange: true },
          yaxis: {
            title: { text: '声量 Z (σ)', standoff: 6 },
            showgrid: true, gridcolor: '#f1f5f9', zeroline: true, zerolinecolor: '#cbd5e1',
            linecolor: '#cbd5e1', fixedrange: true,
          },
          yaxis2: {
            title: { text: '极端占比 (%)', standoff: 6 },
            overlaying: 'y', side: 'right', rangemode: 'tozero',
            showgrid: false, linecolor: '#cbd5e1', fixedrange: true,
          },
          shapes: [
            { type: 'line', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: 1.5, y1: 1.5, line: { color: '#ea580c', width: 1.1, dash: 'dash' } },
            { type: 'line', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: -1.0, y1: -1.0, line: { color: '#64748b', width: 1.1, dash: 'dash' } },
          ],
        },
      });
    }

    // 3) 四大风格板块历史轮动
    const secSeries = s.sectors || {};
    const secTraces = SECTOR_ORDER.map((code) => ({
      type: 'scatter',
      mode: 'lines+markers',
      name: SECTOR_LABELS[code],
      x: dates,
      y: (secSeries[code] && secSeries[code].composite_score) || [],
      connectgaps: false,
      line: { color: SECTOR_COLORS[code], width: 2.0 },
      marker: { size: dates.length <= 20 ? 4.5 : 2.5, color: SECTOR_COLORS[code] },
      hoverinfo: 'skip',
      meta: { unit: '分' },
    }));
    if (secTraces.some((tr) => tr.y.some(isNum))) {
      chartSpecs.set(`chart-${mk}-sectors`, {
        group: mk,
        data: secTraces,
        layout: {
          paper_bgcolor: '#ffffff', plot_bgcolor: '#ffffff',
          font: { family: 'system-ui, -apple-system, sans-serif', color: '#334155', size: 11 },
          margin: { l: 48, r: 18, t: 42, b: 40 },
          showlegend: true,
          legend: { orientation: 'h', x: 0, y: 1.06, xanchor: 'left', yanchor: 'bottom', font: { size: 11 } },
          xaxis: { type: 'date', showgrid: true, gridcolor: '#f1f5f9', linecolor: '#cbd5e1', tickformat: '%m-%d', fixedrange: true },
          yaxis: { title: { text: '情绪分', standoff: 6 }, range: [0, 100], dtick: 20, showgrid: true, gridcolor: '#f1f5f9', linecolor: '#cbd5e1', fixedrange: true },
          shapes: baseShapes100,
        },
      });
    }
  };

  const ovSpec = buildOverviewSpec();
  if (ovSpec) chartSpecs.set('chart-overview-compare', ovSpec);
  buildMarketSpecs('US');
  buildMarketSpecs('CN');

  const clone = (o) => JSON.parse(JSON.stringify(o));
  const parseTs = (raw) => Date.parse(String(raw || '').trim());

  const formatInspectorVal = (val, unit) => {
    if (!isNum(val)) return '—';
    if (unit === 'σ') return fmtSigned(val, 'σ');
    if (unit === '%') return `${val.toFixed(1)}%`;
    return `${val.toFixed(2)}${unit ? ' ' + unit : ''}`;
  };

  const buildChartState = (id, spec, panelEl, targetEl) => {
    if (!spec || !Array.isArray(spec.data) || !spec.data.length) return null;
    const layout = spec.layout || {};
    const hasYAxis2 = Boolean(layout.yaxis2);
    const baseShapes = clone(Array.isArray(layout.shapes) ? layout.shapes : []);
    const map = new Map();
    for (const tr of spec.data) {
      const xs = Array.isArray(tr.x) ? tr.x : [];
      const ys = Array.isArray(tr.y) ? tr.y : [];
      const trYAxis = tr.yaxis || 'y';
      const unit = (tr.meta && tr.meta.unit) || '';
      const color = (tr.line && tr.line.color) || (tr.marker && tr.marker.color) || '#0f766e';
      for (let i = 0; i < xs.length; i += 1) {
        const yv = ys[i];
        if (!isNum(yv)) continue;
        const xv = String(xs[i]);
        let entry = map.get(xv);
        if (!entry) {
          entry = { key: xv, raw: xv, label: xv.slice(0, 10), ts: parseTs(xv), dayKey: xv.slice(0, 10), items: [] };
          map.set(xv, entry);
        }
        entry.items.push({ color, name: tr.name || '', val: yv, unit, yaxis: trYAxis });
      }
    }
    const xList = Array.from(map.values()).sort((a, b) => a.ts - b.ts);
    if (!xList.length) return null;
    const inspectorEl = panelEl ? panelEl.querySelector(`[data-inspector-for="${id}"]`) : null;
    const rangeBtns = panelEl ? Array.from(panelEl.querySelectorAll('[data-chart-range]')) : [];
    const defaultRange = xList.length > 90 ? '90D' : 'ALL';
    return {
      id,
      group: spec.group || id,
      spec,
      hasYAxis2,
      baseShapes,
      xList,
      overlayIndex: spec.data.length,
      overlayIndex2: hasYAxis2 ? spec.data.length + 1 : -1,
      currentIndex: xList.length - 1,
      activeRange: defaultRange,
      panelEl,
      targetEl,
      fixedHeight: window.innerWidth <= 600 ? 260 : 320,
      lastWidth: 0,
      legendCount: spec.data.length,
      desktopMargin: clone(layout.margin || { l: 48, r: 18, t: 38, b: 40 }),
      inspectorEl,
      readoutEl: inspectorEl ? inspectorEl.querySelector('[data-inspector-readout]') : null,
      prevBtn: inspectorEl ? inspectorEl.querySelector('[data-step="-1"]') : null,
      nextBtn: inspectorEl ? inspectorEl.querySelector('[data-step="1"]') : null,
      latestBtn: inspectorEl ? inspectorEl.querySelector('[data-step="latest"]') : null,
      rangeBtns,
      lastPlotlyClickAt: 0,
    };
  };

  const buildPinShapes = (state, idx) => {
    const entry = state.xList[idx];
    return [{
      type: 'line',
      xref: 'x',
      x0: entry.raw,
      x1: entry.raw,
      yref: 'paper',
      y0: 0,
      y1: 1,
      line: { color: '#0f766e', width: 1.5, dash: 'dot' },
      name: 'ei-pin-crosshair',
    }];
  };

  const buildOverlayPoints = (state, idx) => {
    const entry = state.xList[idx];
    const primary = { hx: [], hy: [], hc: [] };
    const secondary = { hx: [], hy: [], hc: [] };
    for (const item of entry.items) {
      const bucket = item.yaxis === 'y2' ? secondary : primary;
      bucket.hx.push(entry.raw);
      bucket.hy.push(item.val);
      bucket.hc.push(item.color);
    }
    return { primary, secondary };
  };

  const renderInspectorReadout = (state) => {
    const entry = state.xList[state.currentIndex];
    if (!entry || !state.inspectorEl || !state.readoutEl) return;
    state.inspectorEl.dataset.pinnedX = entry.label;
    state.inspectorEl.dataset.pinnedIndex = String(state.currentIndex);
    const itemsHtml = entry.items.map((item) => `
      <span class="inspector-item">
        <span class="inspector-dot" style="background:${esc(item.color)}"></span>
        <span class="inspector-name">${esc(item.name)}</span>
        <span class="inspector-val">${esc(formatInspectorVal(item.val, item.unit))}</span>
      </span>
    `).join('');
    state.readoutEl.innerHTML = `<span class="inspector-x">${esc(entry.label)}</span><span class="inspector-items">${itemsHtml}</span>`;
    const atFirst = state.currentIndex <= 0;
    const atLatest = state.currentIndex >= state.xList.length - 1;
    if (state.prevBtn) state.prevBtn.disabled = atFirst;
    if (state.nextBtn) state.nextBtn.disabled = atLatest;
    if (state.latestBtn) {
      state.latestBtn.disabled = atLatest;
      state.latestBtn.dataset.atLatest = String(atLatest);
    }
  };

  const findIndexOnOrBeforeDay = (state, dayKey) => {
    let best = 0;
    for (let i = 0; i < state.xList.length; i += 1) {
      if (state.xList[i].dayKey <= dayKey) best = i;
      else break;
    }
    return best;
  };

  const findNearestIndexFromX = (state, xVal) => {
    if (xVal === null || xVal === undefined) return -1;
    const str = String(xVal).slice(0, 10);
    const exact = state.xList.findIndex((e) => e.dayKey === str);
    if (exact >= 0) return exact;
    const ts = parseTs(xVal);
    if (!Number.isFinite(ts)) return -1;
    let bestIdx = 0;
    let bestDiff = Infinity;
    for (let i = 0; i < state.xList.length; i += 1) {
      const diff = Math.abs(state.xList[i].ts - ts);
      if (diff < bestDiff) {
        bestDiff = diff;
        bestIdx = i;
      }
    }
    return bestIdx;
  };

  const findNearestIndexFromClick = (state, plot, clientX, clientY) => {
    const fl = plot && plot._fullLayout;
    const xaxis = fl && fl.xaxis;
    const size = fl && fl._size;
    if (!xaxis || !size || typeof xaxis.p2c !== 'function') return -1;
    const rect = plot.getBoundingClientRect();
    const relX = clientX - rect.left - size.l;
    const relY = clientY - rect.top - size.t;
    if (relX < 0 || relX > size.w || relY < 0 || relY > size.h) return -1;
    const clickC = xaxis.p2c(relX);
    if (!Number.isFinite(clickC)) return -1;
    let bestIdx = -1;
    let bestDiff = Infinity;
    for (let i = 0; i < state.xList.length; i += 1) {
      const entry = state.xList[i];
      const cVal = typeof xaxis.d2c === 'function' ? xaxis.d2c(entry.raw) : entry.ts;
      if (!Number.isFinite(cVal)) continue;
      const diff = Math.abs(cVal - clickC);
      if (diff < bestDiff) {
        bestDiff = diff;
        bestIdx = i;
      }
    }
    return bestIdx;
  };

  const computeRangeWindow = (state, rangeKey) => {
    if (!state.xList.length) return null;
    const lastTs = state.xList[state.xList.length - 1].ts;
    const firstTs = state.xList[0].ts;
    if (rangeKey === 'ALL' || !Number.isFinite(lastTs)) {
      if (state.xList.length === 1) {
        return [new Date(firstTs - 86400000).toISOString().slice(0, 10), new Date(lastTs + 86400000).toISOString().slice(0, 10)];
      }
      return null;
    }
    const days = rangeKey === '30D' ? 30 : 90;
    const startTs = Math.max(firstTs, lastTs - days * 86400000);
    return [new Date(startTs).toISOString().slice(0, 10), new Date(lastTs + 12 * 3600 * 1000).toISOString().slice(0, 10)];
  };

  const updatePlotPin = async (state, { ensureVisible = false } = {}) => {
    const plot = plots.get(state.id);
    if (!plot || !window.Plotly) return;
    const entry = state.xList[state.currentIndex];
    const relayoutPayload = { shapes: [...state.baseShapes, ...buildPinShapes(state, state.currentIndex)] };
    if (ensureVisible && plot.layout && plot.layout.xaxis && Array.isArray(plot.layout.xaxis.range) && plot.layout.xaxis.range.length === 2) {
      const r0 = parseTs(plot.layout.xaxis.range[0]);
      const r1 = parseTs(plot.layout.xaxis.range[1]);
      if (Number.isFinite(r0) && Number.isFinite(r1) && Number.isFinite(entry.ts) && (entry.ts < r0 || entry.ts > r1)) {
        const span = Math.max(86400000, r1 - r0);
        const pad = Math.min(span * 0.1, 3 * 86400000);
        const startMs = entry.ts < r0 ? entry.ts - pad : entry.ts + pad - span;
        relayoutPayload['xaxis.range'] = [new Date(startMs).toISOString().slice(0, 10), new Date(startMs + span).toISOString().slice(0, 10)];
        relayoutPayload['xaxis.autorange'] = false;
      }
    }
    try {
      await window.Plotly.relayout(plot, relayoutPayload);
      const { primary, secondary } = buildOverlayPoints(state, state.currentIndex);
      await window.Plotly.restyle(plot, { x: [primary.hx], y: [primary.hy], 'marker.line.color': [primary.hc] }, [state.overlayIndex]);
      if (state.hasYAxis2 && state.overlayIndex2 >= 0) {
        await window.Plotly.restyle(plot, { x: [secondary.hx], y: [secondary.hy], 'marker.line.color': [secondary.hc] }, [state.overlayIndex2]);
      }
    } catch {}
  };

  const pinChart = (id, nextIdx, { syncGroup = true, ensureVisible = false, isLatestAction = false } = {}) => {
    const state = chartStates.get(id);
    if (!state) return;
    const clamped = Math.max(0, Math.min(state.xList.length - 1, nextIdx));
    state.currentIndex = clamped;
    renderInspectorReadout(state);
    void updatePlotPin(state, { ensureVisible });

    if (syncGroup && (state.group === 'us' || state.group === 'cn')) {
      const targetDay = state.xList[clamped].dayKey;
      for (const [otherId, other] of chartStates.entries()) {
        if (otherId === id || other.group !== state.group) continue;
        other.currentIndex = isLatestAction ? other.xList.length - 1 : findIndexOnOrBeforeDay(other, targetDay);
        renderInspectorReadout(other);
        void updatePlotPin(other, { ensureVisible: false });
      }
    }
  };

  const applyRangeToChart = async (state, rangeKey) => {
    state.activeRange = rangeKey;
    for (const btn of state.rangeBtns) {
      btn.setAttribute('aria-pressed', String(btn.dataset.chartRange === rangeKey));
    }
    const plot = plots.get(state.id);
    if (!plot || !window.Plotly) return;
    const win = computeRangeWindow(state, rangeKey);
    try {
      if (win) {
        await window.Plotly.relayout(plot, { 'xaxis.range': win, 'xaxis.autorange': false });
      } else {
        await window.Plotly.relayout(plot, { 'xaxis.autorange': true });
      }
    } catch {}
  };

  const getResponsiveCfg = (state, width) => {
    const isNarrow = width < 520;
    const fixedH = window.innerWidth <= 600 ? 260 : 320;
    state.fixedHeight = fixedH;
    if (!isNarrow) {
      return {
        height: fixedH,
        margin: clone(state.desktopMargin),
        nticks: 7,
        tickFont: 10.5,
        legendY: 1.06,
        legendFont: 11,
      };
    }
    const topMargin = state.legendCount <= 2 ? 40 : (state.legendCount === 3 ? 52 : 66);
    const margin = state.hasYAxis2
      ? { l: 42, r: 50, t: topMargin, b: 36 }
      : { l: 42, r: 12, t: topMargin, b: 36 };
    return {
      height: fixedH,
      margin,
      nticks: 4,
      tickFont: 9.5,
      legendY: 1.03,
      legendFont: 9.5,
    };
  };

  const applyResponsiveLayout = (plotLayout, state, width) => {
    const cfg = getResponsiveCfg(state, width);
    plotLayout.width = width;
    plotLayout.height = cfg.height;
    plotLayout.autosize = false;
    plotLayout.dragmode = false;
    plotLayout.margin = cfg.margin;
    plotLayout.xaxis = {
      ...(plotLayout.xaxis || {}),
      fixedrange: true,
      nticks: cfg.nticks,
      tickfont: { size: cfg.tickFont, color: '#64748b' },
    };
    plotLayout.yaxis = {
      ...(plotLayout.yaxis || {}),
      fixedrange: true,
      tickfont: { size: cfg.tickFont, color: '#64748b' },
    };
    if (state.hasYAxis2 && plotLayout.yaxis2) {
      plotLayout.yaxis2 = {
        ...plotLayout.yaxis2,
        fixedrange: true,
        tickfont: { size: cfg.tickFont, color: '#64748b' },
      };
    }
    if (plotLayout.showlegend !== false) {
      plotLayout.legend = {
        ...(plotLayout.legend || {}),
        orientation: 'h',
        x: 0,
        xanchor: 'left',
        y: cfg.legendY,
        yanchor: 'bottom',
        font: { size: cfg.legendFont, color: '#334155' },
      };
    }
    const win = computeRangeWindow(state, state.activeRange);
    if (win) {
      plotLayout.xaxis.range = win;
      plotLayout.xaxis.autorange = false;
    }
  };

  const buildResponsiveRelayout = (state, width) => {
    const cfg = getResponsiveCfg(state, width);
    const payload = {
      width,
      height: cfg.height,
      autosize: false,
      dragmode: false,
      margin: cfg.margin,
      'xaxis.fixedrange': true,
      'xaxis.nticks': cfg.nticks,
      'xaxis.tickfont.size': cfg.tickFont,
      'yaxis.fixedrange': true,
      'yaxis.tickfont.size': cfg.tickFont,
      'legend.y': cfg.legendY,
      'legend.font.size': cfg.legendFont,
    };
    if (state.hasYAxis2) {
      payload['yaxis2.fixedrange'] = true;
      payload['yaxis2.tickfont.size'] = cfg.tickFont;
    }
    return payload;
  };

  const showEmptyPlot = (target, text) => {
    target.classList.add('plot-empty');
    target.style.height = '';
    target.textContent = text;
  };

  // 手势移动区分器（防移动端滑屏触发误点击）
  const gesture = { active: false, moved: false, hasDown: false, pointerId: null, downX: 0, downY: 0, downScrollY: 0 };
  const checkMoved = (cx, cy) => {
    if (Math.hypot(cx - gesture.downX, cy - gesture.downY) > 8 || Math.abs(window.scrollY - gesture.downScrollY) > 6) {
      gesture.moved = true;
    }
  };
  window.addEventListener('pointermove', (ev) => {
    if (gesture.active && ev.pointerId === gesture.pointerId) checkMoved(ev.clientX, ev.clientY);
  }, { passive: true, capture: true });
  window.addEventListener('pointerup', (ev) => {
    if (gesture.active && ev.pointerId === gesture.pointerId) {
      checkMoved(ev.clientX, ev.clientY);
      gesture.active = false;
    }
  }, { passive: true, capture: true });
  window.addEventListener('pointercancel', (ev) => {
    if (gesture.active && ev.pointerId === gesture.pointerId) {
      gesture.moved = true;
      gesture.active = false;
    }
  }, { passive: true, capture: true });

  // 初始化全部图表状态与读数条（离线下也能立即工作）
  const chartNodes = Array.from(document.querySelectorAll('[data-chart-id]'));
  for (const target of chartNodes) {
    const id = target.dataset.chartId;
    const spec = chartSpecs.get(id);
    const panelEl = target.closest('.chart-panel');
    const state = buildChartState(id, spec, panelEl, target);
    if (!state) {
      showEmptyPlot(target, '当前历史交易日样本不足，暂无可绘制走势曲线。');
      continue;
    }
    chartStates.set(id, state);
    renderInspectorReadout(state);
    for (const btn of state.rangeBtns) {
      btn.setAttribute('aria-pressed', String(btn.dataset.chartRange === state.activeRange));
      btn.addEventListener('click', () => {
        void applyRangeToChart(state, btn.dataset.chartRange);
      });
    }
    if (state.prevBtn) {
      state.prevBtn.addEventListener('click', () => pinChart(id, state.currentIndex - 1, { syncGroup: true, ensureVisible: true }));
    }
    if (state.nextBtn) {
      state.nextBtn.addEventListener('click', () => pinChart(id, state.currentIndex + 1, { syncGroup: true, ensureVisible: true }));
    }
    if (state.latestBtn) {
      state.latestBtn.addEventListener('click', () => pinChart(id, state.xList.length - 1, { syncGroup: true, ensureVisible: true, isLatestAction: true }));
    }
    if (panelEl) {
      panelEl.addEventListener('keydown', (ev) => {
        if (ev.key === 'ArrowLeft') {
          ev.preventDefault();
          pinChart(id, state.currentIndex - 1, { syncGroup: true, ensureVisible: true });
        } else if (ev.key === 'ArrowRight') {
          ev.preventDefault();
          pinChart(id, state.currentIndex + 1, { syncGroup: true, ensureVisible: true });
        } else if (ev.key === 'End') {
          ev.preventDefault();
          pinChart(id, state.xList.length - 1, { syncGroup: true, ensureVisible: true, isLatestAction: true });
        }
      });
    }
  }

  let resizeObserver = null;
  const pendingWidths = new Map();
  let resizeTimer = null;

  const mountChart = async (target) => {
    const id = target.dataset.chartId;
    const state = chartStates.get(id);
    if (!state) return;
    if (plots.has(id)) {
      const measured = Math.floor(target.clientWidth);
      if (measured > 0 && Math.abs(measured - state.lastWidth) >= 2 && window.Plotly) {
        state.lastWidth = measured;
        const payload = buildResponsiveRelayout(state, measured);
        target.style.height = `${state.fixedHeight}px`;
        try {
          await window.Plotly.relayout(target, payload);
        } catch {}
      }
      return;
    }
    if (!window.Plotly) {
      showEmptyPlot(target, '图表引擎（Plotly）离线或暂不可达，已切换为纯数据模式；您仍可通过上方读数条、历史日期选择器及下方指标卡与明细表查看全部数据。');
      return;
    }
    const width = Math.floor(target.clientWidth);
    if (width <= 0) return;

    try {
      const plotData = clone(state.spec.data);
      const { primary, secondary } = buildOverlayPoints(state, state.currentIndex);
      plotData.push({
        type: 'scatter', mode: 'markers', showlegend: false, hoverinfo: 'skip',
        name: '__ei_pin_marker__', yaxis: 'y',
        x: primary.hx, y: primary.hy,
        marker: { size: 9, color: '#ffffff', line: { color: primary.hc, width: 2.5 } },
      });
      if (state.hasYAxis2) {
        plotData.push({
          type: 'scatter', mode: 'markers', showlegend: false, hoverinfo: 'skip',
          name: '__ei_pin_marker_y2__', yaxis: 'y2',
          x: secondary.hx, y: secondary.hy,
          marker: { size: 9, color: '#ffffff', line: { color: secondary.hc, width: 2.5 } },
        });
      }
      const plotLayout = clone(state.spec.layout);
      plotLayout.shapes = [...state.baseShapes, ...buildPinShapes(state, state.currentIndex)];
      applyResponsiveLayout(plotLayout, state, width);
      state.lastWidth = width;
      target.classList.remove('plot-empty');
      target.textContent = '';
      target.style.height = `${state.fixedHeight}px`;

      await window.Plotly.newPlot(target, plotData, plotLayout, {
        responsive: false,
        displayModeBar: false,
        scrollZoom: false,
        displaylogo: false,
        doubleClick: false,
      });
      plots.set(id, target);

      target.addEventListener('pointerdown', (ev) => {
        if (ev.pointerType === 'mouse' && ev.button !== 0) return;
        gesture.active = true;
        gesture.moved = false;
        gesture.hasDown = true;
        gesture.pointerId = ev.pointerId;
        gesture.downX = ev.clientX;
        gesture.downY = ev.clientY;
        gesture.downScrollY = window.scrollY;
      }, { passive: true, capture: true });

      if (typeof target.on === 'function') {
        target.on('plotly_click', (ev) => {
          if (gesture.moved || !ev || !Array.isArray(ev.points) || !ev.points.length) return;
          state.lastPlotlyClickAt = performance.now();
          const idx = findNearestIndexFromX(state, ev.points[0].x);
          if (idx >= 0) pinChart(id, idx, { syncGroup: true, ensureVisible: false });
        });
      }

      target.addEventListener('click', (ev) => {
        const moved = gesture.moved || (
          gesture.hasDown && (
            Math.hypot(ev.clientX - gesture.downX, ev.clientY - gesture.downY) > 8 ||
            Math.abs(window.scrollY - gesture.downScrollY) > 6
          )
        );
        gesture.hasDown = false;
        if (moved || performance.now() - state.lastPlotlyClickAt < 120) return;
        const idx = findNearestIndexFromClick(state, target, ev.clientX, ev.clientY);
        if (idx >= 0) pinChart(id, idx, { syncGroup: true, ensureVisible: false });
      });

      if (resizeObserver && state.panelEl) {
        state.panelEl.dataset.observeChartId = id;
        resizeObserver.observe(state.panelEl);
      }
    } catch {
      showEmptyPlot(target, '图表暂无法渲染，可继续通过读数条与下方指标卡查看完整数据。');
    }
  };

  if (typeof ResizeObserver === 'function') {
    const flushWidths = () => {
      resizeTimer = null;
      const updates = Array.from(pendingWidths.entries());
      pendingWidths.clear();
      for (const [id, nextWidth] of updates) {
        const plot = plots.get(id);
        const state = chartStates.get(id);
        if (!plot || !state || !window.Plotly) continue;
        if (Math.abs(nextWidth - state.lastWidth) < 2) continue;
        state.lastWidth = nextWidth;
        const payload = buildResponsiveRelayout(state, nextWidth);
        plot.style.height = `${state.fixedHeight}px`;
        try {
          void window.Plotly.relayout(plot, payload);
        } catch {}
      }
    };
    resizeObserver = new ResizeObserver((entries) => {
      let changed = false;
      for (const entry of entries) {
        const id = entry.target && entry.target.dataset && entry.target.dataset.observeChartId;
        if (!id) continue;
        const plot = plots.get(id);
        const state = chartStates.get(id);
        if (!plot || !state) continue;
        const measured = Math.floor(plot.clientWidth);
        if (measured <= 0) continue;
        if (Math.abs(measured - state.lastWidth) >= 2) {
          pendingWidths.set(id, measured);
          changed = true;
        }
      }
      if (changed) {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(flushWidths, 120);
      }
    });
  }

  const mountVisibleChartsIn = async (rootEl) => {
    if (!rootEl) return;
    const nodes = Array.from(rootEl.querySelectorAll('[data-chart-id]'));
    await Promise.all(nodes.map((node) => mountChart(node)));
  };

  // ==================== Tab 切换与历史日期选择器绑定 ====================
  const tabBtns = Array.from(document.querySelectorAll('[data-tab-target]'));
  const tabPanels = Array.from(document.querySelectorAll('.tab-panel'));
  const tabNav = document.querySelector('.tab-nav');

  const switchTab = async (tabKey) => {
    let activePanel = null;
    for (const btn of tabBtns) {
      const match = btn.dataset.tabTarget === tabKey;
      btn.classList.toggle('is-active', match);
      btn.setAttribute('aria-selected', String(match));
      if (match && tabNav && tabNav.scrollWidth > tabNav.clientWidth + 4) {
        const left = btn.offsetLeft - (tabNav.clientWidth - btn.offsetWidth) / 2;
        tabNav.scrollTo({ left: Math.max(0, left), behavior: 'smooth' });
      }
    }
    for (const panel of tabPanels) {
      const match = panel.id === `panel-${tabKey}`;
      panel.classList.toggle('is-active', match);
      if (match) activePanel = panel;
    }
    if (activePanel) {
      if (window.scrollY > 80) window.scrollTo({ top: 0, behavior: 'auto' });
      await mountVisibleChartsIn(activePanel);
    }
  };

  for (const btn of tabBtns) {
    btn.addEventListener('click', () => {
      void switchTab(btn.dataset.tabTarget);
    });
  }
  for (const jumpBtn of Array.from(document.querySelectorAll('[data-go-tab]'))) {
    jumpBtn.addEventListener('click', () => {
      void switchTab(jumpBtn.dataset.goTab);
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
  }

  for (const marketKey of ['US', 'CN']) {
    const mk = marketKey.toLowerCase();
    const sel = document.getElementById(`select-snapshot-${mk}`);
    if (sel) {
      sel.addEventListener('change', () => {
        renderSnapshotForMarket(marketKey, Number(sel.value) || 0);
      });
    }
    for (const btn of Array.from(document.querySelectorAll(`[data-snap-nav="${marketKey}"]`))) {
      btn.addEventListener('click', () => {
        const currentIdx = sel ? Number(sel.value) || 0 : 0;
        const dir = btn.dataset.dir;
        if (dir === 'prev') renderSnapshotForMarket(marketKey, currentIdx + 1);
        else if (dir === 'next') renderSnapshotForMarket(marketKey, currentIdx - 1);
        else if (dir === 'latest') renderSnapshotForMarket(marketKey, 0);
      });
    }
  }

  // 渲染首屏可见面板图表
  const initialPanel = document.querySelector('.tab-panel.is-active');
  void mountVisibleChartsIn(initialPanel).finally(() => {
    document.documentElement.dataset.dashboardReady = 'true';
  });
});
"""
