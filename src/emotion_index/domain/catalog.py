"""Display metadata shared by daily reports and the public site."""

from datetime import timedelta, timezone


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
SECTOR_EN_NAMES = {
    "TECH_GROWTH": "Technology & Growth",
    "CYCLICAL_FINANCE": "Cyclicals & Financials",
    "DEFENSIVE_DIVIDEND": "Defensives & Dividends",
    "HIGH_BETA_THEME": "High-Beta Themes & Small Caps",
}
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
