"""Pure-memory industry classification, style-prior mapping, and dragon-tiger formatting."""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import Mapping

from emotion_index.domain.market import Market, Sector
from emotion_index.domain.ticker_extractor import normalize_cn_symbol

# ---------------------------------------------------------------------------
# CN industry -> 4-style structural prior mapping
# Covers all 90 THS 881xxx.TI level-2 industries + all 49 Sina fallback names.
# Pure economic-structure prior: NEVER driven by returns or price momentum.
# ---------------------------------------------------------------------------
_CN_THS_TECH: tuple[str, ...] = (
    "半导体", "光学光电子", "其他电子", "消费电子", "电子化学品", "元件",
    "通信设备", "计算机设备", "IT服务", "软件开发", "自动化设备", "电机",
    "电网设备", "其他电源设备", "光伏设备", "风电设备", "电池", "军工电子",
    "军工装备", "生物制品", "医疗器械",
)
_CN_THS_CYCLICAL: tuple[str, ...] = (
    "银行", "证券", "保险", "多元金融", "房地产", "煤炭开采加工",
    "油气开采及服务", "石油加工贸易", "化学原料", "化学制品", "农化制品",
    "化学纤维", "塑料制品", "橡胶制品", "非金属材料", "钢铁", "金属新材料",
    "工业金属", "贵金属", "小金属", "能源金属", "建筑材料", "建筑装饰",
    "通用设备", "专用设备", "工程机械", "轨交设备", "汽车整车", "汽车零部件",
    "汽车服务及其他", "港口航运", "机场航运", "物流", "造纸", "包装印刷",
    "贸易", "环保设备", "家居用品",
)
_CN_THS_DEFENSIVE: tuple[str, ...] = (
    "电力", "燃气", "环境治理", "通信服务", "公路铁路运输", "白酒",
    "饮料制造", "食品加工制造", "种植业与林业", "养殖业", "农产品加工",
    "中药", "化学制药", "医药商业", "医疗服务", "白色家电", "黑色家电",
    "小家电", "厨卫电器", "纺织制造", "服装家纺", "美容护理", "零售",
)
_CN_THS_HIGH_BETA: tuple[str, ...] = (
    "文化传媒", "影视院线", "游戏", "互联网电商", "旅游及酒店", "教育",
    "其他社会服务", "综合",
)

_CN_SINA_TECH: tuple[str, ...] = (
    "电子器件", "电子信息", "发电设备", "飞机制造", "仪器仪表", "电器行业",
)
_CN_SINA_CYCLICAL: tuple[str, ...] = (
    "玻璃行业", "船舶制造", "房地产", "钢铁行业", "化工行业", "化纤行业",
    "金融行业", "交通运输", "机械行业", "建筑建材", "开发区", "摩托车",
    "煤炭行业", "农药化肥", "汽车制造", "塑料制品", "水泥行业", "石油行业",
    "陶瓷行业", "物资外贸", "印刷包装", "有色金属", "造纸行业", "家具行业",
    "纺织机械",
)
_CN_SINA_DEFENSIVE: tuple[str, ...] = (
    "电力行业", "纺织行业", "服装鞋类", "公路桥梁", "供水供气", "环保行业",
    "家电行业", "酿酒行业", "农林牧渔", "食品行业", "生物制药", "商业百货",
    "医疗器械",
)
_CN_SINA_HIGH_BETA: tuple[str, ...] = (
    "传媒娱乐", "酒店旅游", "次新股", "其它行业", "综合行业",
)

CN_THS_INDUSTRY_NAMES: frozenset[str] = frozenset(
    (*_CN_THS_TECH, *_CN_THS_CYCLICAL, *_CN_THS_DEFENSIVE, *_CN_THS_HIGH_BETA)
)
CN_SINA_INDUSTRY_NAMES: frozenset[str] = frozenset(
    (*_CN_SINA_TECH, *_CN_SINA_CYCLICAL, *_CN_SINA_DEFENSIVE, *_CN_SINA_HIGH_BETA)
)

_CN_MAP: dict[str, Sector] = {}
for _name in (*_CN_THS_TECH, *_CN_SINA_TECH):
    _CN_MAP.setdefault(_name, Sector.TECH_GROWTH)
for _name in (*_CN_THS_CYCLICAL, *_CN_SINA_CYCLICAL):
    _CN_MAP.setdefault(_name, Sector.CYCLICAL_FINANCE)
for _name in (*_CN_THS_DEFENSIVE, *_CN_SINA_DEFENSIVE):
    _CN_MAP.setdefault(_name, Sector.DEFENSIVE_DIVIDEND)
for _name in (*_CN_THS_HIGH_BETA, *_CN_SINA_HIGH_BETA):
    _CN_MAP.setdefault(_name, Sector.HIGH_BETA_THEME)
# Extra deterministic CN ETF / index labels
_CN_MAP.update({
    "宽基ETF": Sector.BROAD_MARKET,
    "宽基指数": Sector.BROAD_MARKET,
    "科创成长": Sector.TECH_GROWTH,
    "科技ETF": Sector.TECH_GROWTH,
    "半导体ETF": Sector.TECH_GROWTH,
    "芯片ETF": Sector.TECH_GROWTH,
    "人工智能ETF": Sector.TECH_GROWTH,
    "通信ETF": Sector.TECH_GROWTH,
    "软件ETF": Sector.TECH_GROWTH,
    "机器人ETF": Sector.TECH_GROWTH,
    "新能源ETF": Sector.TECH_GROWTH,
    "军工ETF": Sector.TECH_GROWTH,
    "医药ETF": Sector.DEFENSIVE_DIVIDEND,
    "医疗ETF": Sector.DEFENSIVE_DIVIDEND,
    "红利ETF": Sector.DEFENSIVE_DIVIDEND,
    "红利指数": Sector.DEFENSIVE_DIVIDEND,
    "电力ETF": Sector.DEFENSIVE_DIVIDEND,
    "消费ETF": Sector.DEFENSIVE_DIVIDEND,
    "白酒ETF": Sector.DEFENSIVE_DIVIDEND,
    "债券ETF": Sector.DEFENSIVE_DIVIDEND,
    "银行ETF": Sector.CYCLICAL_FINANCE,
    "证券ETF": Sector.CYCLICAL_FINANCE,
    "金融ETF": Sector.CYCLICAL_FINANCE,
    "有色ETF": Sector.CYCLICAL_FINANCE,
    "煤炭ETF": Sector.CYCLICAL_FINANCE,
    "钢铁ETF": Sector.CYCLICAL_FINANCE,
    "地产ETF": Sector.CYCLICAL_FINANCE,
    "化工ETF": Sector.CYCLICAL_FINANCE,
    "基建ETF": Sector.CYCLICAL_FINANCE,
    "小盘指数": Sector.HIGH_BETA_THEME,
    "小微盘指数": Sector.HIGH_BETA_THEME,
    "北证指数": Sector.HIGH_BETA_THEME,
    "小盘ETF": Sector.HIGH_BETA_THEME,
    "传媒ETF": Sector.HIGH_BETA_THEME,
    "游戏ETF": Sector.HIGH_BETA_THEME,
    "北交所": Sector.HIGH_BETA_THEME,
})
# Note: in THS, 医疗器械 maps to TECH_GROWTH (takes priority via setdefault above).
CN_INDUSTRY_TO_SECTOR: MappingProxyType[str, Sector] = MappingProxyType(_CN_MAP)

# ---------------------------------------------------------------------------
# US canonical Chinese industry names -> 4-style structural prior mapping
# ---------------------------------------------------------------------------
_US_TECH: tuple[str, ...] = (
    "半导体", "半导体设备", "光通信", "光模块", "存储硬件", "软件服务",
    "云计算", "网络安全", "互联网平台", "消费电子", "通信设备", "AI基础设施",
    "科技硬件", "信息技术", "电子元件", "自动化与机器人", "电商与零售",
    "流媒体娱乐", "科技板块ETF", "半导体ETF", "通信服务ETF", "数字媒体",
    "计算机硬件", "网络设备", "算力服务器",
)
_US_CYCLICAL: tuple[str, ...] = (
    "多元银行", "区域银行", "投资银行", "资本市场", "金融服务", "支付服务",
    "资产管理", "财产与意外险", "人寿与健康险", "综合保险", "金融板块ETF",
    "石油与天然气", "油气勘探与开采", "油气炼化与储运", "油田服务",
    "能源板块ETF", "航空航天与防务", "工程机械", "工业集团", "建筑与工程",
    "电气设备", "铁路与货运", "航空运输", "工业板块ETF", "有色金属",
    "黄金与贵金属", "钢铁与矿业", "基础化工", "特种化工", "建筑材料",
    "包装与纸业", "材料板块ETF", "房地产信托", "房地产开发", "汽车制造",
    "零售百货", "餐饮与酒店", "旅游与休闲", "服饰与鞋履", "家居建材",
    "可选消费", "可选消费ETF", "综合金融", "中概电商", "新能源车",
)
_US_DEFENSIVE: tuple[str, ...] = (
    "公用事业", "电力公用事业", "燃气与水务", "可再生公用事业", "公用事业ETF",
    "必需消费", "家庭与个人用品", "食品加工", "饮料与软饮", "烟草与日用品",
    "大型商超", "必需消费ETF", "制药", "生物制药", "医疗器械", "医疗保健服务",
    "管理式医疗", "生命科学工具", "医疗保健ETF", "电信运营", "综合金融控股",
    "高股息ETF", "美债ETF", "债券ETF", "防御红利ETF",
)
_US_HIGH_BETA: tuple[str, ...] = (
    "加密货币", "加密货币交易所", "加密资产代理", "小盘股ETF", "创新主题ETF",
    "杠杆ETF", "量子计算", "商业航天", "太空通信", "核电与前沿能源",
    "散户题材", "电动车与智驾", "AI软件与应用", "互联网券商", "金融科技",
    "社交平台", "广告科技", "院线传媒", "游戏娱乐", "在线医疗", "高弹性题材ETF",
)
_US_BROAD: tuple[str, ...] = ("宽基ETF", "大盘指数")

_US_MAP: dict[str, Sector] = {}
for _name in _US_TECH:
    _US_MAP[_name] = Sector.TECH_GROWTH
for _name in _US_CYCLICAL:
    _US_MAP[_name] = Sector.CYCLICAL_FINANCE
for _name in _US_DEFENSIVE:
    _US_MAP[_name] = Sector.DEFENSIVE_DIVIDEND
for _name in _US_HIGH_BETA:
    _US_MAP[_name] = Sector.HIGH_BETA_THEME
for _name in _US_BROAD:
    _US_MAP[_name] = Sector.BROAD_MARKET
US_INDUSTRY_TO_SECTOR: MappingProxyType[str, Sector] = MappingProxyType(_US_MAP)

# ---------------------------------------------------------------------------
# English GICS / Finnhub / SIC -> canonical Chinese industry names
# ---------------------------------------------------------------------------
GICS_SUBINDUSTRY_TO_ZH: MappingProxyType[str, str] = MappingProxyType({
    # Information Technology
    "semiconductors": "半导体",
    "semiconductor materials & equipment": "半导体设备",
    "semiconductor equipment": "半导体设备",
    "technology hardware, storage & peripherals": "存储硬件",
    "communications equipment": "通信设备",
    "electronic equipment & instruments": "电子元件",
    "electronic components": "电子元件",
    "electronic manufacturing services": "电子元件",
    "technology distributors": "科技硬件",
    "application software": "软件服务",
    "systems software": "云计算",
    "internet services & infrastructure": "AI基础设施",
    "it consulting & other services": "信息技术",
    "data processing & outsourced services": "金融科技",
    # Communication Services
    "interactive media & services": "互联网平台",
    "movies & entertainment": "流媒体娱乐",
    "cable & satellite": "电信运营",
    "integrated telecommunication services": "电信运营",
    "wireless telecommunication services": "电信运营",
    "interactive home entertainment": "游戏娱乐",
    "advertising": "广告科技",
    "broadcasting": "数字媒体",
    "publishing": "数字媒体",
    "alternative carriers": "电信运营",
    # Consumer Discretionary
    "broadline retail": "电商与零售",
    "internet & direct marketing retail": "电商与零售",
    "automobile manufacturers": "汽车制造",
    "automotive parts & equipment": "汽车制造",
    "automotive retail": "零售百货",
    "apparel, accessories & luxury goods": "服饰与鞋履",
    "footwear": "服饰与鞋履",
    "apparel retail": "零售百货",
    "specialty retail": "零售百货",
    "home improvement retail": "家居建材",
    "homebuilding": "房地产开发",
    "household appliances": "家居建材",
    "homefurnishing retail": "家居建材",
    "home furnishings": "家居建材",
    "restaurants": "餐饮与酒店",
    "hotels, resorts & cruise lines": "旅游与休闲",
    "casinos & gaming": "旅游与休闲",
    "leisure facilities": "旅游与休闲",
    "leisure products": "旅游与休闲",
    "distributors": "可选消费",
    "education services": "可选消费",
    "computer & electronics retail": "零售百货",
    # Consumer Staples
    "consumer staples merchandise retail": "大型商超",
    "food retail": "大型商超",
    "drug retail": "医疗保健服务",
    "household products": "家庭与个人用品",
    "personal care products": "家庭与个人用品",
    "personal products": "家庭与个人用品",
    "packaged foods & meats": "食品加工",
    "agricultural products & services": "食品加工",
    "food distributors": "食品加工",
    "soft drinks & non-alcoholic beverages": "饮料与软饮",
    "soft drinks": "饮料与软饮",
    "brewers": "饮料与软饮",
    "distillers & vintners": "饮料与软饮",
    "tobacco": "烟草与日用品",
    # Financials
    "diversified banks": "多元银行",
    "regional banks": "区域银行",
    "investment banking & brokerage": "投资银行",
    "financial exchanges & data": "资本市场",
    "asset management & custody banks": "资产管理",
    "multi-sector holdings": "综合金融控股",
    "specialized finance": "金融服务",
    "consumer finance": "金融服务",
    "commercial & residential mortgage finance": "金融服务",
    "transaction & payment processing services": "支付服务",
    "property & casualty insurance": "财产与意外险",
    "life & health insurance": "人寿与健康险",
    "multi-line insurance": "综合保险",
    "insurance brokers": "综合保险",
    "reinsurance": "财产与意外险",
    # Energy
    "integrated oil & gas": "石油与天然气",
    "oil & gas exploration & production": "油气勘探与开采",
    "oil & gas refining & marketing": "油气炼化与储运",
    "oil & gas storage & transportation": "油气炼化与储运",
    "oil & gas equipment & services": "油田服务",
    # Health Care
    "pharmaceuticals": "制药",
    "biotechnology": "生物制药",
    "health care equipment": "医疗器械",
    "health care supplies": "医疗器械",
    "health care distributors": "医疗保健服务",
    "health care services": "医疗保健服务",
    "health care facilities": "医疗保健服务",
    "health care technology": "医疗器械",
    "managed health care": "管理式医疗",
    "life sciences tools & services": "生命科学工具",
    # Industrials
    "aerospace & defense": "航空航天与防务",
    "industrial conglomerates": "工业集团",
    "industrial machinery & supplies & components": "工程机械",
    "construction machinery & heavy transportation equipment": "工程机械",
    "agricultural & farm machinery": "工程机械",
    "electrical components & equipment": "电气设备",
    "heavy electrical equipment": "电气设备",
    "building products": "建筑材料",
    "construction & engineering": "建筑与工程",
    "rail transportation": "铁路与货运",
    "cargo ground transportation": "铁路与货运",
    "passenger ground transportation": "铁路与货运",
    "air freight & logistics": "铁路与货运",
    "passenger airlines": "航空运输",
    "trading companies & distributors": "工业集团",
    "environmental & facilities services": "工业集团",
    "research & consulting services": "工业集团",
    "human resource & employment services": "工业集团",
    "diversified support services": "工业集团",
    "data processing & outsourced services (industrials)": "工业集团",
    "office services & supplies": "工业集团",
    "commercial printing": "包装与纸业",
    "security & alarm services": "工业集团",
    # Materials
    "specialty chemicals": "特种化工",
    "industrial gases": "基础化工",
    "commodity chemicals": "基础化工",
    "diversified chemicals": "基础化工",
    "fertilizers & agricultural chemicals": "基础化工",
    "copper": "有色金属",
    "aluminum": "有色金属",
    "diversified metals & mining": "有色金属",
    "gold": "黄金与贵金属",
    "steel": "钢铁与矿业",
    "construction materials": "建筑材料",
    "metal, glass & plastic containers": "包装与纸业",
    "paper & plastic packaging products & materials": "包装与纸业",
    # Real Estate
    "health care reits": "房地产信托",
    "industrial reits": "房地产信托",
    "retail reits": "房地产信托",
    "office reits": "房地产信托",
    "multi-family residential reits": "房地产信托",
    "single-family residential reits": "房地产信托",
    "telecom tower reits": "房地产信托",
    "data center reits": "房地产信托",
    "self-storage reits": "房地产信托",
    "specialized reits": "房地产信托",
    "other specialized reits": "房地产信托",
    "hotel & resort reits": "房地产信托",
    "timber reits": "房地产信托",
    "real estate services": "房地产开发",
    # Utilities
    "electric utilities": "电力公用事业",
    "multi-utilities": "公用事业",
    "water utilities": "燃气与水务",
    "gas utilities": "燃气与水务",
    "independent power producers & energy traders": "可再生公用事业",
    "renewable electricity": "可再生公用事业",
})

GICS_SECTOR_TO_ZH: MappingProxyType[str, str] = MappingProxyType({
    "information technology": "信息技术",
    "technology": "信息技术",
    "communication services": "电信运营",
    "telecommunications": "电信运营",
    "consumer discretionary": "可选消费",
    "consumer staples": "必需消费",
    "financials": "金融服务",
    "energy": "石油与天然气",
    "health care": "医疗保健服务",
    "healthcare": "医疗保健服务",
    "industrials": "工业集团",
    "materials": "基础化工",
    "basic materials": "基础化工",
    "real estate": "房地产信托",
    "utilities": "公用事业",
})

FINNHUB_INDUSTRY_TO_ZH: MappingProxyType[str, str] = MappingProxyType({
    "semiconductors": "半导体",
    "technology": "信息技术",
    "software": "软件服务",
    "communications": "通信设备",
    "media": "数字媒体",
    "internet": "互联网平台",
    "consumer cyclical": "可选消费",
    "retail": "零售百货",
    "auto & truck manufacturers": "汽车制造",
    "automobiles": "汽车制造",
    "auto components": "汽车制造",
    "hotels, restaurants & leisure": "餐饮与酒店",
    "textiles, apparel & luxury goods": "服饰与鞋履",
    "consumer products": "家庭与个人用品",
    "food products": "食品加工",
    "beverages": "饮料与软饮",
    "tobacco": "烟草与日用品",
    "banking": "多元银行",
    "banks": "多元银行",
    "financial services": "金融服务",
    "diversified financial services": "金融服务",
    "insurance": "综合保险",
    "energy": "石油与天然气",
    "oil & gas": "石油与天然气",
    "utilities": "公用事业",
    "biotechnology": "生物制药",
    "pharmaceuticals": "制药",
    "health care": "医疗保健服务",
    "healthcare": "医疗保健服务",
    "life sciences tools & services": "生命科学工具",
    "medical devices": "医疗器械",
    "aerospace & defense": "航空航天与防务",
    "industrial": "工业集团",
    "industrials": "工业集团",
    "machinery": "工程机械",
    "electrical equipment": "电气设备",
    "building": "建筑材料",
    "construction": "建筑与工程",
    "airlines": "航空运输",
    "logistics & transportation": "铁路与货运",
    "road & rail": "铁路与货运",
    "marine": "铁路与货运",
    "chemicals": "基础化工",
    "metals & mining": "有色金属",
    "packaging": "包装与纸业",
    "paper & forest": "包装与纸业",
    "real estate": "房地产信托",
    "reit": "房地产信托",
    "telecommunication": "电信运营",
    "commercial services & supplies": "工业集团",
    "professional services": "工业集团",
    "trading companies & distributors": "工业集团",
    "distributors": "可选消费",
    "diversified consumer services": "可选消费",
    "household durables": "家居建材",
    "leisure products": "旅游与休闲",
    "electronic equipment": "电子元件",
    "cryptocurrency": "加密货币",
    "media & entertainment": "流媒体娱乐",
})


def map_english_industry_to_zh(raw: str | None) -> str | None:
    """Map an English GICS/ICB/Finnhub industry label to a canonical Chinese name."""
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.strip().split()).casefold()
    if not cleaned:
        return None
    for table in (GICS_SUBINDUSTRY_TO_ZH, FINNHUB_INDUSTRY_TO_ZH, GICS_SECTOR_TO_ZH):
        hit = table.get(cleaned)
        if hit:
            return hit
    # Fuzzy keyword fallback for composite labels such as Nasdaq-100 ICB descriptions
    keyword_rules: tuple[tuple[tuple[str, ...], str], ...] = (
        (("semiconductor", "chip"), "半导体"),
        (("software", "saas"), "软件服务"),
        (("cloud", "data center", "hosting"), "云计算"),
        (("cyber", "security"), "网络安全"),
        (("optical", "photonics"), "光通信"),
        (("storage", "memory", "disk"), "存储硬件"),
        (("telecom", "wireless", "cable"), "电信运营"),
        (("internet", "search", "platform"), "互联网平台"),
        (("media", "entertainment", "streaming"), "流媒体娱乐"),
        (("biotech",), "生物制药"),
        (("pharma", "drug"), "制药"),
        (("medical", "health care", "healthcare"), "医疗保健服务"),
        (("bank",), "多元银行"),
        (("insur",), "综合保险"),
        (("broker", "capital market", "asset manage"), "资本市场"),
        (("payment", "fintech"), "支付服务"),
        (("oil", "gas", "petroleum", "energy"), "石油与天然气"),
        (("aerospace", "defense"), "航空航天与防务"),
        (("electric util", "power"), "电力公用事业"),
        (("utilit",), "公用事业"),
        (("reit", "real estate"), "房地产信托"),
        (("auto", "vehicle"), "汽车制造"),
        (("chemical",), "基础化工"),
        (("metal", "mining", "gold", "copper"), "有色金属"),
        (("retail", "commerce"), "零售百货"),
        (("beverage", "drink"), "饮料与软饮"),
        (("food",), "食品加工"),
        (("crypto", "blockchain", "bitcoin"), "加密货币"),
        (("machinery", "industrial"), "工业集团"),
        (("technology", "computer", "hardware"), "科技硬件"),
    )
    for needles, zh in keyword_rules:
        if any(needle in cleaned for needle in needles):
            return zh
    return None


def sic_to_zh_industry(sic: int | str | None) -> str | None:
    """Map an SEC EDGAR 4-digit SIC code to a canonical Chinese industry name."""
    if sic is None or isinstance(sic, bool):
        return None
    try:
        code = int(str(sic).strip())
    except ValueError:
        return None
    if code <= 0:
        return None
    exact: dict[int, str] = {
        3674: "半导体",
        3571: "算力服务器",
        3572: "存储硬件",
        3576: "网络设备",
        3577: "科技硬件",
        3661: "通信设备",
        3663: "通信设备",
        3670: "电子元件",
        3672: "电子元件",
        3679: "电子元件",
        3559: "半导体设备",
        3825: "电子元件",
        3826: "生命科学工具",
        3841: "医疗器械",
        3842: "医疗器械",
        3845: "医疗器械",
        2834: "制药",
        2836: "生物制药",
        7370: "互联网平台",
        7371: "软件服务",
        7372: "软件服务",
        7373: "云计算",
        7374: "云计算",
        7375: "互联网平台",
        5961: "电商与零售",
        3711: "汽车制造",
        3721: "航空航天与防务",
        3724: "航空航天与防务",
        3760: "商业航天",
        6021: "多元银行",
        6022: "区域银行",
        6199: "金融科技",
        6211: "投资银行",
        6282: "资产管理",
        6311: "人寿与健康险",
        6331: "财产与意外险",
        6798: "房地产信托",
        1311: "油气勘探与开采",
        1381: "油田服务",
        2911: "油气炼化与储运",
        4911: "电力公用事业",
        4924: "燃气与水务",
        4931: "公用事业",
        4813: "电信运营",
        4812: "电信运营",
        4841: "流媒体娱乐",
        7812: "流媒体娱乐",
        7830: "院线传媒",
        2080: "饮料与软饮",
        2086: "饮料与软饮",
        2844: "家庭与个人用品",
        5331: "大型商超",
        5411: "大型商超",
        5812: "餐饮与酒店",
        7011: "旅游与休闲",
        4512: "航空运输",
        4011: "铁路与货运",
        3531: "工程机械",
        1040: "黄金与贵金属",
        1000: "有色金属",
        3312: "钢铁与矿业",
    }
    if code in exact:
        return exact[code]
    major = code // 100
    if 1 <= major <= 9:
        return "食品加工"
    if 10 <= major <= 12:
        return "有色金属"
    if major == 13:
        return "油气勘探与开采"
    if major == 14:
        return "建筑材料"
    if 15 <= major <= 17:
        return "建筑与工程"
    if 20 <= major <= 21:
        return "食品加工"
    if 22 <= major <= 23:
        return "服饰与鞋履"
    if 24 <= major <= 25:
        return "家居建材"
    if 26 <= major <= 27:
        return "包装与纸业"
    if major == 28:
        return "基础化工"
    if major == 29:
        return "油气炼化与储运"
    if 30 <= major <= 32:
        return "建筑材料"
    if major == 33:
        return "钢铁与矿业"
    if major == 34:
        return "工业集团"
    if major == 35:
        return "工程机械"
    if major == 36:
        return "电气设备"
    if major == 37:
        return "航空航天与防务"
    if major == 38:
        return "医疗器械"
    if major == 40:
        return "铁路与货运"
    if 41 <= major <= 44:
        return "铁路与货运"
    if major == 45:
        return "航空运输"
    if major == 48:
        return "电信运营"
    if major == 49:
        return "公用事业"
    if 52 <= major <= 59:
        return "零售百货"
    if 60 <= major <= 62:
        return "金融服务"
    if 63 <= major <= 64:
        return "综合保险"
    if major == 65 or major == 67:
        return "房地产信托"
    if major == 70:
        return "旅游与休闲"
    if major == 73:
        return "软件服务"
    if 78 <= major <= 79:
        return "流媒体娱乐"
    if major == 80:
        return "医疗保健服务"
    if major == 87:
        return "工业集团"
    return None


# ---------------------------------------------------------------------------
# Broad-market, crypto, and dual-class symbol normalization constants
# ---------------------------------------------------------------------------
US_BROAD_MARKET_SYMBOLS: frozenset[str] = frozenset({
    "SPY", "QQQ", "DIA", "VOO", "VTI", "VT", "IVV", "SPLG", "RSP",
    "SPX", "NDX", "DJI", "QQQM", "VTV", "VUG", "SCHX", "SCHB", "ITOT",
})
US_CRYPTO_SYMBOLS: frozenset[str] = frozenset({
    "BTC", "ETH", "SOL", "DOGE", "XRP", "ADA", "BNB", "AVAX", "LTC", "LINK",
    "SHIB", "DOT", "SUI", "TON", "BCH", "UNI", "NEAR", "APT", "PEPE", "ARB",
    "OP", "MATIC", "POL", "TRX", "XLM", "ATOM", "FIL", "HBAR", "AAVE", "MKR",
})
US_DUAL_CLASS_MAP: MappingProxyType[str, str] = MappingProxyType({
    "GOOG": "GOOGL",
    "BRK.A": "BRK.B",
})

CN_BROAD_MARKET_INDICES: frozenset[str] = frozenset({
    "SH000001", "SZ399001", "SZ399006", "SH000300", "SZ399300",
    "SH000016", "SH000905", "SH000985", "SH000002", "SZ399005", "SZ399008",
})
CN_INDEX_OVERRIDES: MappingProxyType[str, tuple[str, Sector]] = MappingProxyType({
    "SH000688": ("科创成长", Sector.TECH_GROWTH),
    "SH000852": ("小盘指数", Sector.HIGH_BETA_THEME),
    "BJ899050": ("北证指数", Sector.HIGH_BETA_THEME),
    "000922.CSI": ("红利指数", Sector.DEFENSIVE_DIVIDEND),
    "932000.CSI": ("小微盘指数", Sector.HIGH_BETA_THEME),
    **{code: ("宽基指数", Sector.BROAD_MARKET) for code in CN_BROAD_MARKET_INDICES},
})

# High-specificity style rules come BEFORE broad-market index prefixes so e.g.
# "创业板人工智能ETF", "沪深300红利ETF", "上证券商ETF" route to their style.
_CN_ETF_STYLE_RULES: tuple[tuple[tuple[str, ...], str, Sector], ...] = (
    # TECH_GROWTH
    (("半导体", "芯片"), "半导体ETF", Sector.TECH_GROWTH),
    (("光模块", "算力", "人工智能", "云计算", "信创", "大数据"), "科技ETF", Sector.TECH_GROWTH),
    (("通信", "5g"), "通信ETF", Sector.TECH_GROWTH),
    (("软件",), "软件ETF", Sector.TECH_GROWTH),
    (("机器人",), "机器人ETF", Sector.TECH_GROWTH),
    (("科创",), "科创成长", Sector.TECH_GROWTH),
    (("军工", "航空航天", "航天", "国防"), "军工ETF", Sector.TECH_GROWTH),
    (("光伏", "电池", "新能源", "锂电", "储能", "智能汽车", "智能电车", "新能车"), "新能源ETF", Sector.TECH_GROWTH),
    (("恒生科技", "电子", "科技", "消费电子", "物联网", "ai", "信息技术", "计算机", "创新药", "生物科技"), "科技ETF", Sector.TECH_GROWTH),
    # HIGH_BETA_THEME
    (("中证1000", "中证2000", "微盘", "小盘", "创业200", "国证2000", "1000", "2000"), "小盘ETF", Sector.HIGH_BETA_THEME),
    (("北证", "北交所"), "北证指数", Sector.HIGH_BETA_THEME),
    (("游戏", "电竞"), "游戏ETF", Sector.HIGH_BETA_THEME),
    (("传媒", "影视", "动漫", "文旅", "旅游", "教育", "文化"), "传媒ETF", Sector.HIGH_BETA_THEME),
    # DEFENSIVE_DIVIDEND
    (("红利", "高股息", "股息", "低波"), "红利ETF", Sector.DEFENSIVE_DIVIDEND),
    (("电力", "公用", "绿电", "水电", "核电"), "电力ETF", Sector.DEFENSIVE_DIVIDEND),
    (("白酒", "酒"), "白酒ETF", Sector.DEFENSIVE_DIVIDEND),
    (("中药", "医药", "医疗", "疫苗", "健康"), "医药ETF", Sector.DEFENSIVE_DIVIDEND),
    (("国债", "政金债", "信用债", "可转债", "转债", "货币", "短融", "债券", "城投债", "地方债", "添益", "银华日利"), "债券ETF", Sector.DEFENSIVE_DIVIDEND),
    (("央企", "消费", "食品", "饮料", "家电", "农业", "畜牧", "养殖", "必选"), "消费ETF", Sector.DEFENSIVE_DIVIDEND),
    # CYCLICAL_FINANCE
    (("银行",), "银行ETF", Sector.CYCLICAL_FINANCE),
    (("证券", "券商"), "证券ETF", Sector.CYCLICAL_FINANCE),
    (("保险", "金融"), "金融ETF", Sector.CYCLICAL_FINANCE),
    (("有色", "黄金", "白银", "铜", "铝", "稀土", "矿业", "金属"), "有色ETF", Sector.CYCLICAL_FINANCE),
    (("煤炭",), "煤炭ETF", Sector.CYCLICAL_FINANCE),
    (("钢铁",), "钢铁ETF", Sector.CYCLICAL_FINANCE),
    (("地产", "房地产"), "地产ETF", Sector.CYCLICAL_FINANCE),
    (("化工", "化学"), "化工ETF", Sector.CYCLICAL_FINANCE),
    (("基建", "建材", "工程机械", "建筑", "航运", "港口", "物流", "交通", "能源", "油气", "石油", "资源", "大宗商品", "汽车", "工业", "制造", "周期"), "基建ETF", Sector.CYCLICAL_FINANCE),
    # BROAD_MARKET fallback
    (("沪深300", "上证50", "上证180", "上证380", "上证综指", "上证指数", "深证成指", "深证100", "创业板", "中证500", "中证800", "中证a500", "中证a50", "中证a100", "中证全指", "a50", "a500", "超大盘", "msci", "标普", "纳指", "纳斯达克", "恒生", "日经", "道琼斯", "核心资产", "价值", "成长"), "宽基ETF", Sector.BROAD_MARKET),
)
_AI_ASCII_RE = re.compile(r"(?<![a-z0-9])ai(?![a-z0-9])", re.IGNORECASE)


def classify_cn_etf_name(name: str | None) -> tuple[str | None, Sector | None]:
    """Classify a CN ETF by deterministic Chinese/English name keywords."""
    if not isinstance(name, str):
        return None, None
    compact = "".join(name.strip().split())
    if not compact:
        return None, None
    lowered = compact.casefold()
    for keywords, industry_label, sector in _CN_ETF_STYLE_RULES:
        for kw in keywords:
            if kw == "ai":
                if _AI_ASCII_RE.search(lowered):
                    return industry_label, sector
            elif kw == "5g":
                if "5g" in lowered:
                    return industry_label, sector
            elif kw in ("1000", "2000"):
                # Guard against unrelated numbers like "ETF1000" only matching when paired with index hints
                if f"中证{kw}" in lowered or f"国证{kw}" in lowered:
                    return industry_label, sector
            elif kw in lowered:
                return industry_label, sector
    return None, None


def canonicalize_symbol_for_industry(market: Market, raw_symbol: str) -> tuple[str | None, bool]:
    """Normalize symbol for industry/style lookup, returning (canonical_code, is_crypto)."""
    if not isinstance(raw_symbol, str):
        return None, False
    raw = raw_symbol.strip().upper()
    if not raw:
        return None, False
    if market is Market.CN:
        if raw.endswith(".CSI"):
            return raw, False
        norm = normalize_cn_symbol(raw)
        return norm, False
    is_crypto = False
    if len(raw) > 2 and raw.endswith(".X"):
        raw = raw[:-2]
        is_crypto = True
    canonical = US_DUAL_CLASS_MAP.get(raw, raw)
    if canonical in US_CRYPTO_SYMBOLS:
        is_crypto = True
    return canonical, is_crypto


def resolve_symbol_industry(
    market: Market,
    raw_symbol: str,
    *,
    industry_lookup: Mapping[str, str] | None = None,
    cn_etfs: Mapping[str, str] | None = None,
    cn_indices: Mapping[str, str] | None = None,
) -> str | None:
    """Resolve the canonical Chinese industry label for a CN or US symbol."""
    canonical, is_crypto = canonicalize_symbol_for_industry(market, raw_symbol)
    if not canonical:
        return None
    if market is Market.US:
        if is_crypto:
            return "加密货币"
        if canonical in US_BROAD_MARKET_SYMBOLS:
            return "宽基ETF" if canonical not in {"SPX", "NDX", "DJI"} else "大盘指数"
        if industry_lookup:
            hit = industry_lookup.get(canonical)
            if hit:
                return hit
            # Check raw dual-class alias if catalog stored unnormalized key
            for alias, target in US_DUAL_CLASS_MAP.items():
                if target == canonical and industry_lookup.get(alias):
                    return industry_lookup[alias]
        return None

    # CN market
    if canonical in CN_INDEX_OVERRIDES:
        return CN_INDEX_OVERRIDES[canonical][0]
    if cn_indices and canonical in cn_indices:
        return "宽基指数"
    if industry_lookup:
        hit = industry_lookup.get(canonical)
        if hit:
            return hit
    if cn_etfs and canonical in cn_etfs:
        etf_industry, _ = classify_cn_etf_name(cn_etfs[canonical])
        if etf_industry:
            return etf_industry
    if canonical.startswith("BJ"):
        return "北交所"
    return None


def resolve_symbol_sector(
    market: Market,
    raw_symbol: str,
    *,
    industry_lookup: Mapping[str, str] | None = None,
    cn_etfs: Mapping[str, str] | None = None,
    cn_indices: Mapping[str, str] | None = None,
    fallback_sectors: Mapping[str, Sector] | None = None,
) -> Sector | None:
    """Resolve the structural 4-style sector (or BROAD_MARKET) for a CN or US symbol."""
    canonical, is_crypto = canonicalize_symbol_for_industry(market, raw_symbol)
    if not canonical:
        return None
    if market is Market.US:
        if is_crypto:
            return Sector.HIGH_BETA_THEME
        if canonical in US_BROAD_MARKET_SYMBOLS:
            return Sector.BROAD_MARKET
        industry = resolve_symbol_industry(market, canonical, industry_lookup=industry_lookup)
        if industry and industry in US_INDUSTRY_TO_SECTOR:
            return US_INDUSTRY_TO_SECTOR[industry]
        if fallback_sectors:
            for key in (canonical, raw_symbol.strip().upper()):
                if key in fallback_sectors:
                    return fallback_sectors[key]
        return None

    # CN market
    if canonical in CN_INDEX_OVERRIDES:
        return CN_INDEX_OVERRIDES[canonical][1]
    if cn_indices and canonical in cn_indices:
        return Sector.BROAD_MARKET
    if industry_lookup:
        industry = industry_lookup.get(canonical)
        if industry and industry in CN_INDUSTRY_TO_SECTOR:
            return CN_INDUSTRY_TO_SECTOR[industry]
    if cn_etfs and canonical in cn_etfs:
        _, etf_sector = classify_cn_etf_name(cn_etfs[canonical])
        if etf_sector is not None:
            return etf_sector
    if canonical.startswith("BJ"):
        return Sector.HIGH_BETA_THEME
    if fallback_sectors:
        raw_upper = raw_symbol.strip().upper()
        dotted = f"{canonical[2:]}.{canonical[:2]}" if len(canonical) == 8 else canonical
        for key in (canonical, dotted, raw_upper):
            if key in fallback_sectors:
                return fallback_sectors[key]
    return None


def sector_for_industry_name(market: Market, industry: str | None) -> Sector | None:
    """Map a Chinese industry label directly to its structural style sector."""
    if not industry:
        return None
    table = CN_INDUSTRY_TO_SECTOR if market is Market.CN else US_INDUSTRY_TO_SECTOR
    return table.get(industry.strip())


# ---------------------------------------------------------------------------
# Chinese financial unit formatting & dragon-tiger display helpers
# ---------------------------------------------------------------------------
def format_zh_net_amount(value: float | int | None) -> str:
    """Format RMB net buy/sell amount using Chinese 万/亿 units (e.g. 净买 1.25亿 / 净卖 3,420万)."""
    if value is None or isinstance(value, bool):
        return ""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return ""
    if num != num or num in (float("inf"), float("-inf")):
        return ""
    if abs(num) < 1.0:
        return "净买 0元"
    prefix = "净买" if num > 0 else "净卖"
    mag = abs(num)
    if mag >= 1e8:
        return f"{prefix} {mag / 1e8:.2f}亿"
    if mag >= 1e5:
        return f"{prefix} {round(mag / 1e4):,}万"
    if mag >= 1e4:
        return f"{prefix} {mag / 1e4:.1f}万"
    return f"{prefix} {round(mag):,}元"


def format_dragon_tiger_display(dt: Mapping[str, object] | None) -> dict[str, str] | None:
    """Build badge label, tone, compact meta line, and hover tooltip for a CN dragon-tiger record."""
    if not isinstance(dt, Mapping):
        return None
    appearances_raw = dt.get("appearances")
    if type(appearances_raw) is not int or appearances_raw <= 0:
        return None
    on_latest = bool(dt.get("on_latest_day"))
    has_org = bool(dt.get("has_org"))
    has_hot = bool(dt.get("has_hot_money"))
    latest_date = str(dt.get("latest_date") or "").strip()
    limit_reason = str(dt.get("limit_reason") or "").strip()

    if on_latest:
        if has_org and has_hot:
            badge_text = "今日龙虎榜·机构+游资"
        elif has_org:
            badge_text = "今日龙虎榜·机构"
        elif has_hot:
            badge_text = "今日龙虎榜·游资"
        else:
            badge_text = "今日龙虎榜"
        badge_tone = "today"
    else:
        badge_text = f"5日龙虎榜×{appearances_raw}" if appearances_raw >= 2 else "5日龙虎榜"
        badge_tone = "recent"

    detail_parts: list[str] = []
    if latest_date:
        detail_parts.append(f"最近上榜 {latest_date}")
    if appearances_raw >= 2:
        detail_parts.append(f"近5日 {appearances_raw} 次")
    org_val = dt.get("org_net_value")
    if has_org and isinstance(org_val, (int, float)) and not isinstance(org_val, bool):
        detail_parts.append(f"机构{format_zh_net_amount(org_val)}")
    hot_val = dt.get("hot_money_net_value")
    if has_hot and isinstance(hot_val, (int, float)) and not isinstance(hot_val, bool):
        detail_parts.append(f"游资{format_zh_net_amount(hot_val)}")

    detail_text = " · ".join(detail_parts)
    tooltip_parts = list(detail_parts)
    if limit_reason:
        tooltip_parts.append(f"原因：{limit_reason}")
    tooltip_text = "｜".join(tooltip_parts) if tooltip_parts else badge_text
    return {
        "badge_text": badge_text,
        "badge_tone": badge_tone,
        "detail_text": detail_text,
        "tooltip_text": tooltip_text,
    }
