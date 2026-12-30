"""在独立 AstrBot 数据目录中安装 ZIP，使用内存中的 OneBot 对端。"""

import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

NAME = "astrbot_plugin_pixiv_reborn"


async def exercise(root, archive):
    from aiocqhttp import Event
    from aiocqhttp.api_impl import ResultStore
    from astrbot import __version__
    from astrbot.core import astrbot_config as config
    from astrbot.core import db_helper, sp
    from astrbot.core.astrbot_config_mgr import AstrBotConfigManager
    from astrbot.core.pipeline.context import PipelineContext
    from astrbot.core.pipeline.process_stage.method.star_request import (
        StarRequestSubStage,
    )
    from astrbot.core.pipeline.waking_check.stage import WakingCheckStage
    from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter import (
        AiocqhttpAdapter,
    )
    from astrbot.core.star.context import Context
    from astrbot.core.star.star_manager import PluginManager
    from astrbot.core.umop_config_router import UmopConfigRouter
    from astrbot.core.utils.metrics import Metric

    print("AstrBot", __version__)
    config["wake_prefix"] = ["/"]
    config["admins_id"] = ["99"]
    router = UmopConfigRouter(sp)
    await router.initialize()
    profiles = AstrBotConfigManager(config, router, sp)
    await profiles.initialize()
    adapter = AiocqhttpAdapter(
        {"id": "test-qq", "ws_reverse_host": "localhost", "ws_reverse_port": 0},
        {},
        asyncio.Queue(),
    )
    platforms = SimpleNamespace(platform_insts=[adapter], get_insts=lambda: [adapter])
    context = Context(
        asyncio.Queue(),
        config,
        db_helper,
        Mock(),
        platforms,
        Mock(),
        Mock(),
        SimpleNamespace(default_persona=""),
        profiles,
        Mock(),
        Mock(),
    )
    manager = PluginManager(context, config)
    manager.reserved_plugin_path = str(root / "no-builtins")
    copy = root / archive.name
    shutil.copyfile(archive, copy)
    pipeline = PipelineContext(config, manager, "default")
    waking, handlers = WakingCheckStage(), StarRequestSubStage()
    await waking.initialize(pipeline)
    await handlers.initialize(pipeline)
    ids = iter(range(1, 100))

    async def dispatch(text, group=1234, sender=99):
        raw = Event(
            {
                "time": 1800000000,
                "self_id": 101,
                "post_type": "message",
                "message_type": "group" if group else "private",
                "sub_type": "normal",
                "message_id": next(ids),
                "group_id": group,
                "user_id": sender,
                "sender": {"user_id": sender, "nickname": "测试成员"},
                "message": [{"type": "text", "data": {"text": text}}],
                "raw_message": text,
            }
        )
        event = adapter.create_event(await adapter.convert_message(raw))
        await waking.process(event)
        replies = []
        if not event.is_stopped():
            async for _ in handlers.process(event):
                if result := event.get_result():
                    replies.extend(getattr(part, "text", "") for part in result.chain)
        return "\n".join(replies)

    import re

    from pixivpy3.utils import JsonDict as Obj

    options = dict(
        proxy="http://127.0.0.1:1",
        image_send_method="byte",
        subscription_force_forward=True,
        excluded_keywords=["不推送"],
        subscription_check_interval_minutes=30,
    )
    (root / "data/config" / f"{NAME}_config.json").write_text(
        json.dumps(options), encoding="utf-8"
    )
    attempts, responses, offsets = [], [], []

    class Peer:
        async def send(self, data):
            request = json.loads(data)
            params = request["params"]
            action = request["action"]
            assert action in {
                "send_group_forward_msg",
                "send_private_forward_msg",
                "send_group_msg",
                "send_private_msg",
            }, action
            kind = "group" if "group" in action else "private"
            assert int(params["group_id" if kind == "group" else "user_id"]) == 1234
            raw = json.dumps(params, ensure_ascii=False)
            numbers = set(re.findall(r"artworks/(\d+)", raw))
            assert len(numbers) == 1 and '"image"' in raw, (action, numbers)
            code = responses.pop(0) if responses else 0
            attempts.append((kind, int(numbers.pop()), code))
            asyncio.get_running_loop().call_soon(
                ResultStore.add,
                {
                    "status": "failed" if code else "ok",
                    "retcode": code,
                    "data": None if code else {"message_id": len(attempts)},
                    "echo": request["echo"],
                },
            )

    adapter.bot._wsr_api_clients["101"] = Peer()
    group = "test-qq:GroupMessage:1234"
    private = "test-qq:FriendMessage:1234"
    pages = {}

    def page(*ids, offset=None):
        items = [
            Obj(
                id=i,
                title=f"测试作品{i}",
                user=Obj(id=7, name="画师"),
                type="illust",
                page_count=1,
                meta_pages=[],
                meta_single_page=Obj(),
                image_urls=Obj(medium="https://example.invalid/art.png"),
                tags=[Obj(name="不推送")] if i == 10 else [],
            )
            for i in ids
        ]
        return Obj(
            illusts=items,
            next_url=None
            if offset is None
            else f"https://app-api.pixiv.net/v1/user/illusts?user_id=7&offset={offset}&type=illust",
        )

    def feed(artist, offset=0):
        assert artist == 7
        offsets.append(offset)
        data = pages[offset]
        if isinstance(data, Exception):
            raise data
        return data

    def setup():
        meta = context.get_registered_star(NAME)
        plugin = meta.star_cls
        assert plugin.sub_service.scheduler.running
        assert plugin.client_wrapper._refresh_task is not None
        plugin.client_wrapper.authenticate = AsyncMock(return_value=True)
        plugin.client.user_detail = Mock(return_value=Obj(user=Obj(name="画师", id=7)))
        plugin.client.user_illusts = Mock(side_effect=feed)
        package = meta.module.__package__
        db = sys.modules[package + ".infra.database"]
        media = sys.modules[package + ".media.pixiv_utils"]
        assert Path(db.db.database).is_relative_to(root / "data/plugin_data")
        media.download_image = AsyncMock(
            return_value=(Path(meta.module.__file__).parent / "logo.png").read_bytes()
        )
        return plugin, db

    async def reload_plugin(previous):
        refresh = previous.client_wrapper._refresh_task
        assert await manager.reload(NAME) == (True, None)
        assert previous.sub_service._stopped and refresh.done()
        return setup()

    def progress(db):
        return {
            s.session_id: s.last_notified_illust_id for s in db.get_all_subscriptions()
        }

    with patch.object(Metric, "upload", new=AsyncMock()):
        await manager.install_plugin_from_file(str(copy))
        metadata = context.get_registered_star(NAME)
        assert metadata.initialized
        assert Path(metadata.module.__file__).is_relative_to(root / "data/plugins")
        plugin, db = setup()
        assert "订阅" in await dispatch("/pixiv_help")
        assert "认证失败" not in await dispatch("/pixiv")
        plugin.client.search_illust = Mock(return_value=page())
        assert "未找到相关插画" in await dispatch("/pixiv 风景")
        plugin.client.search_illust.assert_called_once()
        config_text = await dispatch("/pixiv_config show")
        assert (
            "subscription_enabled" in config_text and "refresh_token" not in config_text
        ), config_text
        assert "管理员" in await dispatch(
            "/pixiv_config subscription_enabled false", sender=12
        )
        assert plugin.sub_service.scheduler.running
        assert "已更新" in await dispatch("/pixiv_config subscription_max_pages 2")
        assert "已更新" in await dispatch("/pixiv_config subscription_enabled false")
        assert plugin.sub_service is None
        assert "未启用" in await dispatch("/pixiv_subscribe_add 7")
        assert await manager.reload(NAME) == (True, None)
        plugin = context.get_registered_star(NAME).star_cls
        assert (
            plugin.sub_service is None and not plugin.pixiv_config.subscription_enabled
        )
        assert plugin.pixiv_config.subscription_max_pages == 2
        assert "已更新" in await dispatch("/pixiv_config subscription_enabled true")
        plugin, db = setup()
        assert "已更新" in await dispatch("/pixiv_config subscription_max_pages 0")
        assert plugin.pixiv_config.subscription_max_pages == 0
        print(
            "Admin-only settings, persisted disabled state and immediate restart passed"
        )
        pages[0] = TimeoutError()
        reply = await dispatch("/pixiv_subscribe_add 7")
        assert "只记录起点" in reply and "待建立起点" in await dispatch(
            "/pixiv_subscribe_list"
        ), reply
        assert "暂无画师" in await dispatch(
            "/pixiv_subscribe_list", group=0, sender=1234
        )
        plugin, db = await reload_plugin(plugin)
        pages[0] = page(3, 2, 1)
        await plugin.sub_service.check_subscriptions()
        assert progress(db) == {group: 3} and attempts == [], (progress(db), attempts)
        print("Initial timeout, reloaded, baseline only", progress(db))
        pages[0] = page(7, 6, offset=2)
        pages[2] = TimeoutError()
        await plugin.sub_service.check_subscriptions()
        assert progress(db) == {group: 3} and offsets[-2:] == [0, 2] and not attempts
        plugin, db = await reload_plugin(plugin)
        pages[2] = page(5, 4, 3)
        await plugin.sub_service.check_subscriptions()
        assert progress(db) == {group: 7} and attempts == [
            ("group", i, 0) for i in (4, 5, 6, 7)
        ], (progress(db), attempts)
        plugin, db = await reload_plugin(plugin)
        before = len(offsets)
        await plugin.sub_service.check_subscriptions()
        assert len(attempts) == 4 and offsets[before:] == [0]
        print(
            "Interrupted second page, retry after reload, fetched once, oldest first, no duplicates",
            attempts,
        )
        pages[0] = page()
        reply = await dispatch("/pixiv_subscribe_add 7", group=0, sender=1234)
        assert "没有作品" in reply and progress(db)[private] < 0, (reply, progress(db))
        pages[0] = page(8)
        await plugin.sub_service.check_subscriptions()
        assert progress(db) == {group: 8, private: 8}
        assert set(attempts[4:]) == {("group", 8, 0), ("private", 8, 0)}
        assert "已取消" in await dispatch(
            "/pixiv_subscribe_remove 7", group=0, sender=1234
        )
        pages[0] = page(9, 8)
        responses.append(1200)
        await plugin.sub_service.check_subscriptions()
        assert progress(db) == {group: 8} and attempts[-1] == ("group", 9, 1200)
        plugin, db = await reload_plugin(plugin)
        pages[0] = page(10, 9, 8)
        await plugin.sub_service.check_subscriptions()
        assert progress(db) == {group: 10} and attempts[6:] == [
            ("group", 9, 1200),
            ("group", 9, 0),
        ]
        assert "已处理至 10" in await dispatch("/pixiv_subscribe_list")
        assert "已取消" in await dispatch("/pixiv_subscribe_remove 7")
        assert progress(db) == {}
        print(
            "Verified empty artist, first post, same group and private ID, timeout, filter and unsubscribe",
            attempts[4:],
        )
        refresh = plugin.client_wrapper._refresh_task
        await manager.turn_off_plugin(NAME)
        await asyncio.sleep(0)
        assert (
            refresh.done()
            and plugin.sub_service._stopped
            and not plugin.sub_service.scheduler.running
        )


async def run(root, archive):
    from astrbot.core import db_helper, sp

    try:
        await db_helper.initialize()
        await sp.initialize()
        await exercise(root, archive)
    finally:
        await sp.close()
        await db_helper.engine.dispose()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        for item in ("config", "plugins"):
            (Path(directory) / "data" / item).mkdir(parents=True)
        os.environ["ASTRBOT_ROOT"] = directory
        sys.path.insert(0, directory)
        asyncio.run(run(Path(directory), Path(sys.argv[1]).resolve()))
    print(NAME, "ZIP install, commands, simulated OneBot, reload and shutdown passed")
