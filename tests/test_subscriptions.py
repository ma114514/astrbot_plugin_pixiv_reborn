"""使用临时 SQLite、真实 Pixiv SDK 数据对象和模拟网络对端的订阅回归。"""

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import peewee as pw
from pixivpy3 import AppPixivAPI
from pixivpy3.utils import JsonDict as Obj

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot.api.message_components import Image
from astrbot_plugin_pixiv_reborn.domain.tag import set_filter_config_source
from astrbot_plugin_pixiv_reborn.handlers.subscribe import SubscribeHandler
from astrbot_plugin_pixiv_reborn.infra import database as db
from astrbot_plugin_pixiv_reborn.infra.config import PixivConfig, PixivConfigManager
from astrbot_plugin_pixiv_reborn.handlers.misc import MiscHandler
from astrbot_plugin_pixiv_reborn.media.pixiv_utils import init_pixiv_utils
from astrbot_plugin_pixiv_reborn.services import subscription as service
from astrbot_plugin_pixiv_reborn.services.artist_feed import (
    EMPTY_BASELINE,
    PENDING_BASELINE,
    fetch_artist_page,
)

GROUP = "qq:GroupMessage:1"
PRIVATE = "qq:FriendMessage:1"


def art(number, **extra):
    fields = dict(
        id=number,
        title=f"作品{number}",
        user=Obj(id=7, name="画师"),
        tags=[],
        page_count=1,
        meta_pages=[],
        meta_single_page=Obj(),
        type="illust",
        image_urls=Obj(medium=f"https://example.invalid/{number}.jpg"),
    )
    return Obj(fields | extra)


def page(*ids, offset=None):
    url = (
        None
        if offset is None
        else f"https://app-api.pixiv.net/v1/user/illusts?user_id=7&type=illust&offset={offset}&filter=for_ios"
    )
    return Obj(illusts=[art(i) if isinstance(i, int) else i for i in ids], next_url=url)


def event(session=GROUP):
    return SimpleNamespace(unified_msg_origin=session, plain_result=str)


async def reply(generator):
    result = [text async for text in generator]
    if len(result) != 1:
        raise AssertionError(result)
    return result[0]


class Subscriptions(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / "subscriptions.db"
        self.config = PixivConfig(
            {"subscription_force_forward": False, "excluded_keywords": ["屏蔽"]}
        )
        self.client = Mock(parse_qs=AppPixivAPI.parse_qs)
        self.client.user_detail.return_value = Obj(user=Obj(id=7, name="画师"))
        self.client.user_illusts.return_value = page(3, 2, 1)
        self.api = SimpleNamespace(
            client_api=self.client,
            authenticate=AsyncMock(return_value=True),
            call_pixiv_api=AsyncMock(side_effect=lambda fn, *a, **kw: fn(*a, **kw)),
        )
        self.ctx = SimpleNamespace(send_message=AsyncMock(return_value=True))
        self.handler = SubscribeHandler(self.api, self.config)
        self.restart()
        init_pixiv_utils(self.client, self.config, self.root)
        set_filter_config_source(self.config)
        self.addCleanup(set_filter_config_source, None)
        self.addCleanup(db.db.close)
        self.enterContext(
            patch.object(service, "asyncio", Mock(wraps=asyncio, sleep=AsyncMock()))
        )

    def restart(self):
        db.initialize_database(self.file)
        self.job = service.SubscriptionService(self.api, self.config, self.ctx)
        self.job.send_update = AsyncMock(return_value=True)
        self.addAsyncCleanup(self.job.stop)

    async def add(self, source=GROUP, artist="7"):
        return await reply(self.handler.pixiv_subscribe_add(event(source), artist))

    async def listing(self, source=GROUP):
        return await reply(self.handler.pixiv_subscribe_list(event(source)))

    def cursor(self, source=GROUP):
        return db.list_subscriptions(source)[0].last_notified_illust_id

    def deliveries(self):
        return [
            (call.args[0].session_id, call.args[1].id)
            for call in self.job.send_update.await_args_list
        ]

    def subscribe(self, cursor=3, source=GROUP):
        ok, _ = db.add_subscription(source, "7", "画师", cursor)
        self.assertTrue(ok)

    async def test_failed_baseline_established_once_after_restart(self):
        self.client.user_illusts.side_effect = [
            TimeoutError(),
            None,
            page(1, 3, 2, offset=3),
            page(4, 3, 2),
        ]
        self.assertIn("只记录起点", await self.add())
        self.assertEqual(self.cursor(), PENDING_BASELINE)
        self.assertIn("待建立起点", await self.listing())
        self.restart()
        await self.job.check_subscriptions()
        self.assertEqual(self.cursor(), PENDING_BASELINE)
        await self.job.check_subscriptions()
        self.assertEqual(self.cursor(), 3)
        self.assertFalse(self.deliveries())
        self.restart()
        await self.job.check_subscriptions()
        self.assertEqual(self.deliveries(), [(GROUP, 4)])
        self.assertIn("已处理至 4", await self.listing())

    async def test_confirmed_empty_artist_receives_first_post(self):
        self.client.user_illusts.return_value = page()
        self.assertIn("没有作品", await self.add())
        self.assertEqual(self.cursor(), EMPTY_BASELINE)
        self.assertIn("暂无作品", await self.listing())
        self.restart()
        self.client.user_illusts.side_effect = [page(3, 2, offset=2), page(1)]
        await self.job.check_subscriptions()
        self.assertEqual(self.deliveries(), [(GROUP, 1), (GROUP, 2), (GROUP, 3)])
        self.assertEqual(self.cursor(), 3)

    async def test_pending_then_confirmed_empty(self):
        self.subscribe(PENDING_BASELINE)
        self.client.user_illusts.side_effect = [page(), page(9)]
        await self.job.check_subscriptions()
        self.assertEqual(self.cursor(), EMPTY_BASELINE)
        await self.job.check_subscriptions()
        self.assertEqual(self.deliveries(), [(GROUP, 9)])

    async def test_bad_payload_stays_pending_until_confirmed(self):
        self.subscribe(PENDING_BASELINE)
        for response in (
            None,
            Obj(error=Obj(message="timeout"), illusts=[]),
            Obj(),
            Obj(illusts=""),
            page(offset=5),
            page(0),
            page(True),
            page(art(2, user=Obj(id=99))),
            page(art("3")),
            page(art(None)),
        ):
            with self.subTest(response=response):
                self.client.user_illusts.return_value = response
                await self.job.check_subscriptions()
                self.assertEqual(self.cursor(), PENDING_BASELINE)
        self.assertFalse(self.deliveries())

    async def test_no_create_on_authentication_or_artist_lookup_failure(self):
        self.api.authenticate.return_value = False
        self.assertIn("认证失败", await self.add())
        self.client.user_detail.assert_not_called()
        self.api.authenticate.return_value = True
        self.client.user_detail.side_effect = [
            TimeoutError(),
            None,
            Obj(user=Obj(id=9)),
            Obj(error="invalid"),
        ]
        for _ in range(4):
            self.assertIn("未添加订阅", await self.add())
        self.assertEqual(db.get_all_subscriptions(), [])
        self.client.user_illusts.assert_not_called()

    async def test_invalid_artist_and_disabled_commands_do_not_hit_api(self):
        for invalid in ("", "0", "--1", "", "²", "9" * 80, "9223372036854775808"):
            self.assertIn("有效", await self.add(artist=invalid))
            self.assertIn(
                "有效",
                await reply(self.handler.pixiv_subscribe_remove(event(), invalid)),
            )
        self.config.subscription_enabled = False
        self.assertIn("未启用", await self.add())
        self.assertIn("未启用", await self.listing())
        self.assertIn(
            "未启用", await reply(self.handler.pixiv_subscribe_remove(event(), "7"))
        )
        await self.job.check_subscriptions()
        self.api.authenticate.assert_not_called()

    async def test_duplicate_keeps_prior_progress_and_name(self):
        self.client.user_illusts.return_value = page(2, 3, 1)
        await self.add(artist="007")
        self.client.user_illusts.return_value = page(7)
        self.assertIn("已订阅", await self.add())
        self.assertEqual(self.cursor(), 3)
        self.assertEqual(len(db.get_all_subscriptions()), 1)

    async def test_group_private_and_second_platform_do_not_collide(self):
        other = "another:GroupMessage:1"
        for source in (GROUP, PRIVATE, other):
            await self.add(source)
            self.assertIn("画师", await self.listing(source))
        self.assertEqual(len(db.get_all_subscriptions()), 3)
        self.assertIn(
            "已取消",
            await reply(self.handler.pixiv_subscribe_remove(event(PRIVATE), "007")),
        )
        self.assertIn("暂无画师", await self.listing(PRIVATE))
        self.assertEqual(self.cursor(other), 3)
        self.assertEqual(self.cursor(), 3)
        self.assertIn(
            "未订阅",
            await reply(self.handler.pixiv_subscribe_remove(event(PRIVATE), "7")),
        )

    async def test_gap_restored_in_order_and_no_duplicates_after_reload(self):
        self.subscribe()
        self.client.user_illusts.side_effect = [page(7, 6, offset=2), TimeoutError()]
        await self.job.check_subscriptions()
        self.assertEqual(self.cursor(), 3)
        self.assertFalse(self.deliveries())
        self.restart()
        self.client.user_illusts.side_effect = [
            page(7, 6, offset=2),
            page(5, 4, offset=4),
            page(3, 2, offset=6),
        ]
        await self.job.check_subscriptions()
        self.assertEqual(self.deliveries(), [(GROUP, i) for i in range(4, 8)])
        self.assertEqual(
            [x.kwargs for x in self.client.user_illusts.call_args_list],
            [{}, {"offset": 2}, {}, {"offset": 2}, {"offset": 4}],
        )
        self.assertEqual(self.cursor(), 7)
        self.restart()
        self.client.user_illusts.side_effect = [page(7, 6, offset=2)]
        await self.job.check_subscriptions()
        self.assertFalse(self.deliveries())
        self.assertEqual(self.client.user_illusts.call_count, 6)

    async def test_real_sdk_params_are_scoped_and_monotone(self):
        for next_url in (
            "page2",
            "?user_id=9&offset=20",
            "?offset=1",
            "?offset=-2",
            "?offset=a",
            "?offset=2",
            "?offset=",
            "?offset=0",
            "?offset=000",
            123,
        ):
            data = page(9, 8)
            data.next_url = next_url
            self.client.user_illusts.return_value = data
            with self.subTest(url=next_url), self.assertRaises(ValueError):
                await fetch_artist_page(self.api, 7, 2)

    async def test_page_overlap_deduplicated_missing_old_id(self):
        self.subscribe()
        self.client.user_illusts.side_effect = [
            page(6, 7, 6, offset=3),
            page(6, 5, 4, offset=6),
            page(4, 2, offset=8),
        ]
        await self.job.check_subscriptions()
        self.assertEqual(self.deliveries(), [(GROUP, i) for i in (4, 5, 6, 7)])
        self.assertEqual(self.cursor(), 7)

    async def test_invalid_intermediate_or_stuck_page_never_crosses_gap(self):
        self.subscribe()
        for middle in (
            page(7, 6, offset=4),
            page(6, 7),
            page(),
            page(5, 4, offset=2),
            page(0),
            Obj(error=True),
        ):
            self.client.user_illusts.side_effect = [page(7, 6, offset=2), middle]
            await self.job.check_subscriptions()
            self.assertEqual(self.cursor(), 3)
            self.assertFalse(self.deliveries())

    async def test_one_query_per_page_for_mixed_session_progress(self):
        self.subscribe(3)
        self.subscribe(6, PRIVATE)
        self.subscribe(PENDING_BASELINE, "third")
        self.client.user_illusts.side_effect = [page(7, 6, offset=2), TimeoutError()]
        await self.job.check_subscriptions()
        self.assertEqual(self.client.user_illusts.call_count, 2)
        self.assertEqual(self.deliveries(), [(PRIVATE, 7)])
        self.assertEqual(
            (self.cursor(), self.cursor(PRIVATE), self.cursor("third")), (3, 7, 7)
        )
        self.restart()
        self.client.user_illusts.side_effect = [page(7, 6, offset=2), page(5, 4, 3)]
        await self.job.check_subscriptions()
        self.assertEqual(self.deliveries(), [(GROUP, i) for i in range(4, 8)])

    async def test_send_failure_stops_one_session_and_resume_from_first_missing(self):
        self.subscribe()
        self.subscribe(3, PRIVATE)
        self.client.user_illusts.return_value = page(7, 6, 5, 4, 3)
        self.job.send_update.side_effect = lambda sub, item: not (
            sub.session_id == GROUP and item.id == 5
        )
        await self.job.check_subscriptions()
        self.assertEqual((self.cursor(), self.cursor(PRIVATE)), (4, 7))
        self.restart()
        await self.job.check_subscriptions()
        self.assertEqual(self.deliveries(), [(GROUP, i) for i in (5, 6, 7)])
        self.assertEqual((self.cursor(), self.cursor(PRIVATE)), (7, 7))

    async def test_non_boolean_send_results_and_raised_error_do_not_advance(self):
        self.subscribe()
        self.client.user_illusts.return_value = page(5, 4)
        self.job.send_update.side_effect = [1, None, "ok", TimeoutError(), False]
        for _ in range(5):
            await self.job.check_subscriptions()
            self.assertEqual(self.cursor(), 3)
        self.assertEqual(self.deliveries(), [(GROUP, 4)] * 5)

    async def test_filtered_posts_advance_without_delivery(self):
        self.subscribe()
        self.client.user_illusts.return_value = page(
            art(6, tags=[Obj(name="test", translated_name="屏蔽词")]),
            5,
            art(4, x_restrict=1),
            3,
        )
        await self.job.check_subscriptions()
        self.assertEqual(self.deliveries(), [(GROUP, 5)])
        self.assertEqual(self.cursor(), 6)

    async def test_atomic_write_failure_stops_batch(self):
        self.subscribe()
        self.client.user_illusts.return_value = page(6, 5, 4, 3)
        with patch.object(
            db.Subscription, "update", side_effect=pw.OperationalError("full")
        ):
            await self.job.check_subscriptions()
        self.assertEqual(self.deliveries(), [(GROUP, 4)])
        self.assertEqual(self.cursor(), 3)

    async def test_conditional_progress_and_unsubscribe_during_send(self):
        self.subscribe()
        stale = db.get_all_subscriptions()[0]
        self.assertTrue(db.update_last_notified_id(db.get_all_subscriptions()[0], 4))
        self.assertFalse(db.update_last_notified_id(stale, 8))
        self.assertFalse(db.update_last_notified_id(db.get_all_subscriptions()[0], 3))
        self.client.user_illusts.return_value = page(7, 6, 5, 4)

        async def replace(sub, item):
            db.remove_subscription(GROUP, "7")
            self.subscribe(7)
            return True

        self.job.send_update.side_effect = replace
        await self.job.check_subscriptions()
        self.assertEqual(self.deliveries(), [(GROUP, 5)])
        self.assertEqual(self.cursor(), 7)

    async def test_cancelled_fetch_and_parallel_poll_cannot_advance(self):
        self.subscribe()
        entered = asyncio.Event()

        async def slow(*args, **kwargs):
            entered.set()
            await asyncio.Event().wait()

        self.api.call_pixiv_api.side_effect = slow
        running = asyncio.create_task(self.job.check_subscriptions())
        await asyncio.wait_for(entered.wait(), 1)
        await self.job.check_subscriptions()
        self.assertEqual(self.api.call_pixiv_api.await_count, 1)
        await self.job.stop()
        self.assertTrue(running.cancelled())
        self.assertEqual(self.cursor(), 3)
        self.assertFalse(self.deliveries())

    async def test_no_subscriptions_does_not_authenticate(self):
        await self.job.check_subscriptions()
        self.api.authenticate.assert_not_called()

    def real_delivery(self, forward=False):
        self.config.subscription_force_forward = forward
        del self.job.send_update
        self.subscribe()

    async def test_real_url_message_needs_true_ack(self):
        self.real_delivery()
        self.client.user_illusts.return_value = page(4, 3)
        self.ctx.send_message.side_effect = [False, None, 1, TimeoutError(), True]
        for expected in (3, 3, 3, 3, 4):
            await self.job.check_subscriptions()
            self.assertEqual(self.cursor(), expected)
        await self.job.check_subscriptions()
        self.assertEqual(self.ctx.send_message.await_count, 5)
        for call in self.ctx.send_message.await_args_list:
            scope, message = call.args
            self.assertEqual(scope, GROUP)
            self.assertEqual(service.image_count(message.chain), 1)
            self.assertIn("artworks/4", message.chain[-1].text)

    async def test_real_forward_node_requires_all_images(self):
        self.real_delivery(True)
        self.client.user_illusts.return_value = page(
            art(
                4,
                page_count=2,
                meta_pages=[
                    Obj(image_urls=Obj(medium=f"https://example.invalid/{i}.jpg"))
                    for i in (1, 2)
                ],
            )
        )
        with (
            patch(
                "astrbot_plugin_pixiv_reborn.media.pixiv_utils.download_image",
                AsyncMock(return_value=b"mock-file"),
            ),
            patch(
                "astrbot_plugin_pixiv_reborn.media.pixiv_utils.build_image_from_bytes",
                AsyncMock(return_value=Image.fromURL("https://example.invalid/1.jpg")),
            ),
        ):
            await self.job.check_subscriptions()
        self.assertEqual(self.cursor(), 4)
        self.assertEqual(self.ctx.send_message.await_count, 1)
        self.assertEqual(
            service.image_count(self.ctx.send_message.await_args.args[1].chain), 2
        )

    async def test_incomplete_forward_and_fallback_do_not_advance(self):
        self.real_delivery(True)
        self.client.user_illusts.return_value = page(
            art(
                4,
                page_count=2,
                meta_pages=[
                    Obj(image_urls=Obj(medium="https://example.invalid/1.jpg")),
                    Obj(image_urls=Obj()),
                ],
            )
        )
        with patch(
            "astrbot_plugin_pixiv_reborn.media.pixiv_utils.download_image",
            AsyncMock(return_value=None),
        ):
            await self.job.check_subscriptions()
        self.assertEqual(self.cursor(), 3)
        self.assertEqual(self.ctx.send_message.await_count, 1)

    async def test_multi_page_detail_missing_and_keyword_recheck(self):
        self.real_delivery()
        self.client.user_illusts.return_value = page(art(4, page_count=2))
        full = art(4, page_count=2, meta_pages=[Obj(), Obj()], tags=[Obj(name="屏蔽")])
        self.client.illust_detail.side_effect = [
            TimeoutError(),
            Obj(illust=art(4)),
            Obj(illust=full),
        ]
        for expected in (3, 3, 4):
            await self.job.check_subscriptions()
            self.assertEqual(self.cursor(), expected)
        self.ctx.send_message.assert_not_awaited()

    async def test_explicit_single_page_limit_allows_one_image(self):
        self.real_delivery()
        self.config.subscription_max_pages = 1
        self.client.user_illusts.return_value = page(art(4, page_count=4), 3)
        await self.job.check_subscriptions()
        self.assertEqual(self.cursor(), 4)
        self.client.illust_detail.assert_not_called()
        self.ctx.send_message.assert_awaited_once()

    async def test_forward_unknown_does_not_immediately_resend(self):
        self.real_delivery(True)
        self.client.user_illusts.return_value = page(4)

        async def forward(*args, **kwargs):
            yield service.CaptureEvent().chain_result(
                [Image.fromURL("https://example.invalid/1.jpg")]
            )

        self.ctx.send_message.side_effect = [None, False, True]
        with patch.object(service, "send_forward_message", forward):
            await self.job.check_subscriptions()
            self.assertEqual(self.cursor(), 3)
            self.assertEqual(self.ctx.send_message.await_count, 1)
            await self.job.check_subscriptions()
            self.assertEqual(self.cursor(), 4)
            self.assertEqual(self.ctx.send_message.await_count, 3)

    async def test_unsubscribe_during_page_build_blocks_send(self):
        self.real_delivery(True)
        self.client.user_illusts.return_value = page(4)

        async def forward(*args, **kwargs):
            db.remove_subscription(GROUP, "7")
            yield service.CaptureEvent().chain_result(
                [Image.fromURL("https://example.invalid/1.jpg")]
            )

        with patch.object(service, "send_forward_message", forward):
            await self.job.check_subscriptions()
        self.assertFalse(db.get_all_subscriptions())
        self.ctx.send_message.assert_not_awaited()

    async def test_pagination_does_not_stop_at_an_arbitrary_page_limit(self):
        self.subscribe(3)
        pages = [page(i, i - 1, offset=106 - i) for i in range(104, 4, -2)]
        self.client.user_illusts.side_effect = pages + [page(4, 3)]
        await self.job.check_subscriptions()
        self.assertEqual(self.deliveries(), [(GROUP, i) for i in range(4, 105)])
        self.assertEqual(self.cursor(), 104)
        self.assertEqual(self.client.user_illusts.call_count, 51)

    async def test_corrupt_storage_is_not_replaced(self):
        self.file.write_bytes(b"invalid storage")
        with self.assertRaises(pw.DatabaseError):
            self.restart()
        self.assertEqual(self.file.read_bytes(), b"invalid storage")

    async def test_secret_values_do_not_appear_in_settings_log(self):
        cfg = PixivConfig(
            {
                "refresh_token": "token-example",
                "proxy": "http://name:example-password@localhost:8999",
            }
        )
        self.assertNotIn("token-example", cfg.get_config_info())
        self.assertNotIn("example-password", cfg.get_config_info())

    async def test_missing_pagination_info_does_not_imply_end_of_list(self):
        self.subscribe()
        for partial in (
            Obj(illusts=[art(7), art(6)]),
            Obj(illusts=[art(8)], next_url=None, error={}),
        ):
            self.client.user_illusts.return_value = partial
            await self.job.check_subscriptions()
            self.assertEqual(self.cursor(), 3)
            self.assertFalse(self.deliveries())

    async def test_detail_applies_all_enabled_filters_before_delivery(self):
        self.real_delivery()
        self.client.user_illusts.return_value = page(art(4, page_count=2))
        self.client.illust_detail.return_value = Obj(
            illust=art(4, page_count=2, meta_pages=[Obj(), Obj()], x_restrict=1)
        )
        await self.job.check_subscriptions()
        self.assertEqual(self.cursor(), 4)
        self.ctx.send_message.assert_not_awaited()

    async def test_interruption_after_successful_prefix_resumes_with_next_id(self):
        self.subscribe()
        self.client.user_illusts.return_value = page(7, 6, 5, 4, 3)
        started = asyncio.Event()

        async def stop_at_five(sub, item):
            if item.id == 5:
                started.set()
                await asyncio.Event().wait()
            return True

        self.job.send_update.side_effect = stop_at_five
        task = asyncio.create_task(self.job.check_subscriptions())
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.cursor(), 4)
        self.restart()
        await self.job.check_subscriptions()
        self.assertEqual(self.deliveries(), [(GROUP, i) for i in (5, 6, 7)])

    async def test_timeout_uses_deadline_and_keeps_previous_cursor(self):
        self.subscribe()

        async def never_returns(*args, **kwargs):
            await asyncio.Event().wait()

        self.api.call_pixiv_api.side_effect = never_returns
        with patch(
            "astrbot_plugin_pixiv_reborn.services.artist_feed.API_TIMEOUT", 0.01
        ):
            await asyncio.wait_for(self.job.check_subscriptions(), 2)
        self.assertEqual(self.cursor(), 3)
        self.assertFalse(self.deliveries())


class PluginSettings(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        class Config(dict):
            def save_config(self):
                self.saved = self.copy()

        self.raw = Config(subscription_enabled=True, proxy="placeholder")
        self.config = PixivConfig(self.raw)
        self.manager = PixivConfigManager(self.config)
        self.admin = SimpleNamespace(plain_result=str, is_admin=lambda: True)
        self.member = SimpleNamespace(plain_result=str, is_admin=lambda: False)
        self.account = Mock()
        self.api = SimpleNamespace(
            client_api=self.account,
            authenticate=AsyncMock(return_value=True),
            call_pixiv_api=AsyncMock(return_value=Obj()),
        )
        self.misc = MiscHandler(self.api, self.config)

    async def test_config_requires_admin_and_excludes_connection_options(self):
        change = self.manager.handle_config_command
        self.assertIn(
            "管理员", await change(self.member, "subscription_enabled", "false")
        )
        for field in ("proxy", "refresh_token", "api_proxy_host", "image_proxy_host"):
            text = await change(self.admin, field, "example-value")
            self.assertNotIn("example-value", text)
            self.assertIn("WebUI", text)
            self.assertNotIn("placeholder", await change(self.admin, field))
        self.assertNotIn("proxy", await change(self.member, "show"))
        self.assertTrue(self.config.subscription_enabled)
        self.assertEqual(
            self.raw, {"subscription_enabled": True, "proxy": "placeholder"}
        )

    async def test_config_persists_typed_options_with_bounds(self):
        for key, value, actual in [
            ("subscription_enabled", "off", False),
            ("ai_detection_mode", "field_only", "field_only"),
            ("ai_filter_mode", "过滤_AI_作品", "过滤 AI 作品"),
            ("subscription_max_pages", "200", 200),
            ("subscription_max_pages", "0", 0),
        ]:
            msg = await self.manager.handle_config_command(self.admin, key, value)
            self.assertIn("已更新", msg)
            self.assertEqual(getattr(PixivConfig(self.raw.saved), key), actual)
        previous = self.raw.copy()
        for key, value in [
            ("subscription_enabled", "unknown"),
            ("ai_detection_mode", "invalid"),
            ("subscription_max_pages", "201"),
            ("subscription_max_pages", "-1"),
            ("subscription_max_pages", "1.2"),
        ]:
            msg = await self.manager.handle_config_command(self.admin, key, value)
            self.assertNotIn("已更新", msg)
        self.assertEqual(self.raw, previous)

    async def test_config_write_failure_does_not_change_runtime_or_config(self):
        previous = self.raw.copy()
        with patch.object(self.raw, "save_config", side_effect=OSError()):
            for key, value in [
                ("subscription_enabled", "off"),
                ("subscription_max_pages", "10"),
            ]:
                text = await self.manager.handle_config_command(self.admin, key, value)
                self.assertIn("保存失败", text)
        self.assertTrue(self.config.subscription_enabled)
        self.assertEqual(self.config.subscription_max_pages, 0)
        self.assertEqual(self.raw, previous)

    async def test_account_filter_keeps_local_and_remote_outcomes_distinct(self):
        show = self.misc.pixiv_ai_show_settings
        self.assertIn("管理员", await reply(show(self.member, "true")))
        self.api.authenticate.assert_not_awaited()
        self.assertIn("已更新", await reply(show(self.admin, "false")))
        self.api.call_pixiv_api.assert_awaited_once_with(
            self.account.user_edit_ai_show_settings, setting="false"
        )
        self.assertEqual(self.raw.saved["ai_filter_mode"], "过滤 AI 作品")
        self.api.call_pixiv_api.return_value = Obj(error=Obj(message="error"))
        self.assertIn("未确认", await reply(show(self.admin, "true")))
        self.api.call_pixiv_api.return_value = Obj()
        with patch.object(self.raw, "save_config", side_effect=OSError()):
            self.assertIn("本地配置保存失败", await reply(show(self.admin, "true")))
        self.assertEqual(self.config.ai_filter_mode, "过滤 AI 作品")
        self.assertEqual(self.raw["ai_filter_mode"], "过滤 AI 作品")
