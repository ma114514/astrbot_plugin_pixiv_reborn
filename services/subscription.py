"""画师订阅检查与推送。所有会话共用一次分页查询，各自确认处理进度。"""

import asyncio
from datetime import datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from astrbot.api import logger

from ..domain.tag import build_detail_message
from ..infra.database import get_all_subscriptions, is_current, update_last_notified_id
from ..infra.message import CaptureEvent, image_count
from ..media.pixiv_utils import filter_items, send_forward_message, send_pixiv_image
from .artist_feed import API_TIMEOUT, PENDING_BASELINE, fetch_artist_page

SEND_TIMEOUT = 60


class SubscriptionService:
    def __init__(self, client_wrapper, pixiv_config, context):
        self.client_wrapper = client_wrapper
        self.client = client_wrapper.client_api
        self.pixiv_config = pixiv_config
        self.context = context
        self.scheduler = AsyncIOScheduler(timezone="Asia/Shanghai")
        self._running = None
        self._stopped = False

    def start(self):
        if not self.scheduler.running and not self._stopped:
            self.scheduler.add_job(
                self.check_subscriptions,
                "interval",
                minutes=self.pixiv_config.subscription_check_interval_minutes,
                next_run_time=datetime.now(self.scheduler.timezone)
                + timedelta(seconds=10),
                max_instances=1,
                coalesce=True,
            )
            self.scheduler.start()

    async def stop(self):
        self._stopped = True
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        current = self._running
        if current is not None and current is not asyncio.current_task():
            current.cancel()
            await asyncio.gather(current, return_exceptions=True)

    async def check_subscriptions(self):
        if self._stopped or self._running or not self.pixiv_config.subscription_enabled:
            return
        self._running = asyncio.current_task()
        try:
            groups = {}
            for sub in get_all_subscriptions():
                groups.setdefault(sub.target_id, []).append(sub)
            if not groups or not await self.client_wrapper.authenticate():
                return
            for index, (target, subs) in enumerate(groups.items()):
                if index:
                    await asyncio.sleep(3)
                try:
                    await self.check_artist_updates_aggregated(int(target), subs)
                except Exception as exc:
                    logger.warning(
                        f"画师 {target} 订阅检查失败（{type(exc).__name__}），下轮重试"
                    )
        finally:
            self._running = None

    async def check_artist_updates_aggregated(self, artist_id: int, subs: list):
        """只有从第一页连续查到各自旧进度的会话，才能处理本轮作品。"""
        waiting = list(subs)
        ready = []
        by_id = {}
        offset = 0
        oldest = None
        while waiting:
            try:
                page = await fetch_artist_page(self.client_wrapper, artist_id, offset)
                page_oldest = min((row.id for row in page.items), default=None)
                if oldest is not None and (
                    page_oldest is None or page_oldest >= oldest
                ):
                    raise ValueError("作品分页未向前推进")
            except Exception as exc:
                logger.warning(
                    f"画师 {artist_id} 作品列表在位置 {offset} 中断（{type(exc).__name__}），"
                    f"{len(waiting)} 个未查到起点的会话保留进度。"
                )
                break

            oldest = page_oldest
            for item in page.items:
                by_id.setdefault(item.id, item)

            remaining = []
            for sub in waiting:
                cursor = sub.last_notified_illust_id
                if cursor == PENDING_BASELINE:
                    # 只以本轮第一页建立起点。即使本轮有新作也不向该会话回推。
                    try:
                        update_last_notified_id(sub, page.baseline)
                    except Exception as exc:
                        logger.warning(
                            f"保存订阅起点失败（{type(exc).__name__}），下轮重试"
                        )
                elif page.next_offset is None or oldest <= cursor:
                    ready.append(sub)
                else:
                    remaining.append(sub)
            waiting = remaining
            offset = page.next_offset

        if not ready or not by_id:
            return
        ordered = [by_id[key] for key in sorted(by_id)]
        results = await asyncio.gather(
            *(self._send_artist_updates_to_sub(sub, ordered) for sub in ready),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, Exception):
                logger.warning(
                    f"画师 {artist_id} 推送中断（{type(result).__name__}），保留已提交进度"
                )

    async def _send_artist_updates_to_sub(self, sub, ordered: list):
        """按作品 ID 递增处理。单个会话失败不会阻塞其他会话。"""
        if sub.last_notified_illust_id == PENDING_BASELINE:
            return
        sent = False
        for illust in ordered:
            if illust.id <= sub.last_notified_illust_id:
                continue
            accepted, _ = filter_items([illust], f"画师订阅 {sub.target_name}")
            if accepted:
                if sent:
                    await asyncio.sleep(1.5)
                if not is_current(sub):
                    return
                if await self.send_update(sub, accepted[0]) is not True:
                    logger.warning(f"作品 {illust.id} 未确认送达，下轮从该作品重试")
                    return
                sent = True
            if not update_last_notified_id(sub, illust.id):
                return

    @staticmethod
    def _required_pages(illust, limit: int) -> int:
        count = max(1, int(getattr(illust, "page_count", 1) or 1))
        return min(limit, count) if limit > 0 else count

    async def _ensure_full_pages(self, illust, needed: int):
        if needed <= 1 or len(getattr(illust, "meta_pages", None) or []) >= needed:
            return illust
        detail = await asyncio.wait_for(
            self.client_wrapper.call_pixiv_api(self.client.illust_detail, illust.id),
            timeout=API_TIMEOUT,
        )
        full = getattr(detail, "illust", None)
        if not full or full.id != illust.id or len(full.meta_pages or []) < needed:
            raise ValueError("作品页面不完整")
        return full

    async def _deliver(self, sub, message):
        if self._stopped or not is_current(sub):
            return None
        return await asyncio.wait_for(
            self.context.send_message(sub.session_id, message), timeout=SEND_TIMEOUT
        )

    async def send_update(self, sub, illust) -> bool:
        """仅明确送达所需图片或补查后命中过滤规则时完成该作品。"""
        try:
            limit = self.pixiv_config.subscription_max_pages
            needed = self._required_pages(illust, limit)
            full = await self._ensure_full_pages(illust, needed)
            if full is not illust:
                accepted, _ = filter_items([full], f"画师订阅 {sub.target_name}")
                if not accepted:
                    return True
                illust = full
            event = CaptureEvent()
            summary = build_detail_message(illust)
            if self.pixiv_config.subscription_force_forward or needed > 1:
                async for message in send_forward_message(
                    self.client,
                    event,
                    [illust],
                    build_detail_message,
                    send_all_pages=True,
                    max_pages=limit,
                    summary_text=summary,
                    single_batch=True,
                ):
                    # 单批合并转发。有缺图时不发送残缺的转发，改用逐页路径。
                    if not message or image_count(message.chain) != needed:
                        break
                    delivered = await self._deliver(sub, message)
                    if delivered is True:
                        return True
                    if delivered is not False:
                        return False
                    break

            delivered_count = 0
            async for message in send_pixiv_image(
                self.client,
                event,
                illust,
                summary,
                self.pixiv_config.show_details,
                send_all_pages=True,
                max_pages=limit,
            ):
                if not message or image_count(message.chain) != 1:
                    return False
                if await self._deliver(sub, message) is not True:
                    return False
                delivered_count += 1
            return delivered_count == needed
        except Exception as exc:
            logger.warning(f"作品 {illust.id} 推送失败（{type(exc).__name__}）")
            return False
