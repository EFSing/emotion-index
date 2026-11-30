"""Direct public Chinese financial flash news feeds."""

from urllib.parse import parse_qs, urlsplit

from emotion_index.integrations.providers.http import Feed, PaginatedFeed, json_list, read_json_rows, with_query

WSCN_ROWS = ("data", "items")
SINA_ROWS = ("result", "data", "feed", "list")
EASTMONEY_ROWS = ("data", "fastNewsList")
WSCN_URL = "https://api-one-wscn.awtmt.com/apiv1/content/lives"
SINA_URL = "https://zhibo.sina.com.cn/api/zhibo/feed"
EASTMONEY_URL = "https://np-weblist.eastmoney.com/comm/web/getFastNewsList"


def _next_sina_page(url: str, body: bytes) -> str | None:
    if not read_json_rows(body, *SINA_ROWS):
        return None
    page = int(parse_qs(urlsplit(url).query)["page"][0])
    return with_query(url, page=page + 1)


def feeds(config: dict) -> tuple[Feed, ...]:
    wscn = config["wscn_live"]
    sina = config["sina_zhibo"]
    eastmoney = config["eastmoney_flash"]
    return (
        *(Feed("chinese_news", f"wscn_live:{channel}",
               with_query(WSCN_URL, channel=channel, client="pc", limit=wscn["limit"]), json_list(*WSCN_ROWS))
          for channel in wscn["channels"]),
        PaginatedFeed(
            "chinese_news", f"sina_zhibo:{sina['zhibo_id']}",
            with_query(SINA_URL, zhibo_id=sina["zhibo_id"], page=1, page_size=sina["page_size"]),
            json_list(*SINA_ROWS), max_pages=sina["max_pages"], next_url=_next_sina_page,
        ),
        *(Feed("chinese_news", f"eastmoney_flash:{column}",
               with_query(EASTMONEY_URL, client="web", biz="web_724", fastColumn=column, sortEnd="",
                          pageSize=eastmoney["page_size"], req_trace=1), json_list(*EASTMONEY_ROWS))
          for column in eastmoney["fast_columns"]),
    )
