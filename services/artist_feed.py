"""画师订阅的作品列表。只有确认空列表才能从画师的第一件作品开始推送。"""

import asyncio
from dataclasses import dataclass
from typing import Any

# 已存储的游标为正数时，表示已经处理到该作品。
PENDING_BASELINE = 0
EMPTY_BASELINE = -1
API_TIMEOUT = 30
MAX_ID = 2**63 - 1


@dataclass(frozen=True)
class ArtistPage:
    items: tuple[Any, ...]
    next_offset: int | None

    @property
    def baseline(self) -> int:
        return max((item.id for item in self.items), default=EMPTY_BASELINE)


async def fetch_artist_page(wrapper, artist_id: int, offset: int = 0) -> ArtistPage:
    """始终调用同一画师的 SDK 接口，只从下一页链接提取分页位置。"""
    client = wrapper.client_api
    kwargs = {"offset": offset} if offset else {}
    result = await asyncio.wait_for(
        wrapper.call_pixiv_api(client.user_illusts, artist_id, **kwargs),
        timeout=API_TIMEOUT,
    )
    items = getattr(result, "illusts", None)
    if (
        getattr(result, "error", None) is not None
        or not isinstance(items, list)
        or (isinstance(result, dict) and "next_url" not in result)
    ):
        raise ValueError("画师作品列表不可用")
    for item in items:
        number = getattr(item, "id", None)
        if type(number) is not int or not 0 < number <= MAX_ID:
            raise ValueError("作品 ID 无效")
        owner = getattr(getattr(item, "user", None), "id", None)
        if owner is not None and str(owner) != str(artist_id):
            raise ValueError("作品的画师 ID 不符")

    next_url = getattr(result, "next_url", None)
    if not items and (offset or next_url):
        raise ValueError("分页返回空列表")
    next_offset = None
    if next_url is not None:
        if not isinstance(next_url, str) or not next_url:
            raise ValueError("下一页链接无效")
        params = client.parse_qs(next_url)
        if not isinstance(params, dict) or str(params.get("user_id", artist_id)) != str(
            artist_id
        ):
            raise ValueError("分页画师 ID 不符")
        raw = str(params.get("offset", ""))
        if (
            not raw.isascii()
            or not raw.isdigit()
            or len(raw) > 19
            or not offset < int(raw) <= MAX_ID
        ):
            raise ValueError("下一页位置无效")
        next_offset = int(raw)
    return ArtistPage(tuple(items), next_offset)
