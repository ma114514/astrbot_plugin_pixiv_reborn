import asyncio

import peewee as pw
from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent

from ..infra.database import add_subscription, list_subscriptions, remove_subscription
from ..services.artist_feed import (
    API_TIMEOUT,
    EMPTY_BASELINE,
    MAX_ID,
    PENDING_BASELINE,
    fetch_artist_page,
)


def _artist_id(raw: str) -> int | None:
    if not raw or not raw.isascii() or not raw.isdigit() or len(raw) > 19:
        return None
    value = int(raw)
    return value if 0 < value <= MAX_ID else None


class SubscribeHandler:
    """按会话管理画师订阅。"""

    def __init__(self, client_wrapper, pixiv_config):
        self.client_wrapper = client_wrapper
        self.client = client_wrapper.client_api
        self.pixiv_config = pixiv_config

    async def pixiv_subscribe_add(self, event: AstrMessageEvent, artist_id: str = ""):
        if not self.pixiv_config.subscription_enabled:
            yield event.plain_result("订阅功能未启用。")
            return

        artist = _artist_id(artist_id)
        if artist is None:
            yield event.plain_result(
                "请输入有效的画师 ID。用法 /pixiv_subscribe_add <画师ID>"
            )
            return
        try:
            if not await self.client_wrapper.authenticate():
                yield event.plain_result(self.pixiv_config.get_auth_error_message())
                return
            detail = await asyncio.wait_for(
                self.client_wrapper.call_pixiv_api(self.client.user_detail, artist),
                timeout=API_TIMEOUT,
            )
            user = getattr(detail, "user", None)
            if getattr(detail, "error", None) or not user:
                raise ValueError("未找到画师")
            if getattr(user, "id", None) is not None and str(user.id) != str(artist):
                raise ValueError("画师 ID 不符")
            name = getattr(user, "name", None) or str(artist)
        except Exception as exc:
            logger.warning(f"未能确认画师 {artist}（{type(exc).__name__}）")
            yield event.plain_result("无法确认画师，未添加订阅。请检查 ID 或稍后重试。")
            return

        try:
            baseline = (await fetch_artist_page(self.client_wrapper, artist)).baseline
        except Exception as exc:
            logger.warning(f"画师 {artist} 的订阅起点待确认（{type(exc).__name__}）")
            baseline = PENDING_BASELINE
        _, message = add_subscription(
            event.unified_msg_origin, str(artist), name, baseline
        )
        yield event.plain_result(message)

    async def pixiv_subscribe_remove(
        self, event: AstrMessageEvent, artist_id: str = ""
    ):
        if not self.pixiv_config.subscription_enabled:
            yield event.plain_result("订阅功能未启用。")
            return
        artist = _artist_id(artist_id)
        if artist is None:
            yield event.plain_result(
                "请输入有效的画师 ID。用法 /pixiv_subscribe_remove <画师ID>"
            )
            return
        _, message = remove_subscription(event.unified_msg_origin, str(artist))
        yield event.plain_result(message)

    async def pixiv_subscribe_list(self, event: AstrMessageEvent):
        if not self.pixiv_config.subscription_enabled:
            yield event.plain_result("订阅功能未启用。")
            return
        try:
            subs = list_subscriptions(event.unified_msg_origin)
        except pw.PeeweeException:
            logger.exception("读取画师订阅失败")
            yield event.plain_result("无法读取订阅，请检查数据库后重试。")
            return
        if not subs:
            yield event.plain_result("当前会话暂无画师订阅。")
            return
        lines = []
        for sub in subs:
            cursor = sub.last_notified_illust_id
            if cursor == PENDING_BASELINE:
                progress = "待建立起点"
            elif cursor == EMPTY_BASELINE:
                progress = "暂无作品"
            else:
                progress = f"已处理至 {cursor}"
            lines.append(f"{sub.target_name} ({sub.target_id}) · {progress}")
        yield event.plain_result("\n".join(lines))
