from typing import Dict, Any

from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star
from astrbot.api import logger
from astrbot.api.all import command

from .infra.database import initialize_database
from .services.subscription import SubscriptionService
from .media.pixiv_utils import init_pixiv_utils
from .infra.help import init_help_manager, get_help_message
from .infra.paths import get_plugin_data_dir
from .domain.tag import set_filter_config_source

from .infra.config import PixivConfig, PixivConfigManager

from . import __version__
from .core.client import PixivClientWrapper
from .handlers.illust import IllustHandler
from .handlers.user import UserHandler
from .handlers.subscribe import SubscribeHandler
from .handlers.misc import MiscHandler


class PixivSearchPlugin(Star):
    """
    AstrBot 插件，用于通过 Pixiv API 搜索插画。
    配置通过 AstrBot WebUI 进行管理。
    用法:
        /pixiv <标签1>,<标签2>,...  搜索 Pixiv 插画
        /pixiv help                 查看帮助信息
    可在配置中设置认证信息、返回数量和 R18 过滤模式。
    """

    def __init__(self, context: Context, config: Dict[str, Any]):
        """初始化 Pixiv 插件"""
        super().__init__(context, config)
        self.config = config

        # 1.初始化配置管理器

        self.pixiv_config = PixivConfig(self.config)
        self.config_manager = PixivConfigManager(self.pixiv_config)

        # 2. 初始化核心客户端 (Facade 持有核心组件)
        self.client_wrapper = PixivClientWrapper(self.pixiv_config)
        self.client = self.client_wrapper.client_api

        # 3. 初始化各个子系统 (Handlers)，把工具给它们
        self.illust_handler = IllustHandler(self.client_wrapper, self.pixiv_config)
        self.user_handler = UserHandler(self.client_wrapper, self.pixiv_config)
        self.subscribe_handler = SubscribeHandler(
            self.client_wrapper, self.pixiv_config
        )
        self.misc_handler = MiscHandler(self.client_wrapper, self.pixiv_config)

        self.sub_service = None

    async def initialize(self) -> None:
        """AstrBot 生命周期：插件加载完成后执行异步初始化。"""
        await super().initialize()

        data_dir = get_plugin_data_dir()
        self.temp_dir = data_dir / "temp"
        self.temp_dir.mkdir(parents=True, exist_ok=True)

        # 初始化 PixivUtils 模块
        init_pixiv_utils(self.client, self.pixiv_config, self.temp_dir)
        set_filter_config_source(self.pixiv_config)

        # 初始化帮助消息管理器
        init_help_manager()

        # 初始化数据库
        initialize_database()

        # 记录初始化信息
        logger.info(f"Pixiv 插件配置加载：{self.pixiv_config.get_config_info()}")

        # 启动后台刷新任务
        self.client_wrapper.start_refresh_task()

        await self._apply_subscription_setting()

    async def _apply_subscription_setting(self) -> None:
        """启动、停用订阅时保持单一的轮询任务。"""
        if self.pixiv_config.subscription_enabled:
            if self.sub_service is None:
                self.sub_service = SubscriptionService(
                    self.client_wrapper, self.pixiv_config, self.context
                )
                self.sub_service.start()
        elif self.sub_service is not None:
            service, self.sub_service = self.sub_service, None
            await service.stop()

    @staticmethod
    def info() -> Dict[str, Any]:
        """返回插件元数据"""
        return {
            "name": "astrbot_plugin_pixiv_reborn",
            "author": "vmoranv-reborn, ma114514",
            "description": "Pixiv 图片搜索",
            "version": __version__,
            "homepage": "https://github.com/ma114514/astrbot_plugin_pixiv_reborn",
        }

    # --------插画类

    @command("pixiv")
    async def pixiv_search_illust(self, event: AstrMessageEvent, tags: str = ""):
        """处理 /pixiv 命令，默认为标签搜索功能"""
        async for result in self.illust_handler.pixiv_search_illust(event, tags):
            yield result

    @command("pixiv_illust_new")
    async def pixiv_illust_new(
        self,
        event: AstrMessageEvent,
        content_type: str = "illust",
        max_illust_id: str = "",
    ):
        """获取大家的新插画作品"""
        async for result in self.illust_handler.pixiv_illust_new(
            event, content_type, max_illust_id
        ):
            yield result

    @command("pixiv_recommended")
    async def pixiv_recommended(self, event: AstrMessageEvent, args: str = ""):
        """获取 Pixiv 推荐作品"""
        async for result in self.illust_handler.pixiv_recommended(event, args):
            yield result

    @command("pixiv_and")
    async def pixiv_and(self, event: AstrMessageEvent, tags: str = ""):
        """处理 /pixiv_and 命令，进行 AND 逻辑深度搜索"""
        async for result in self.illust_handler.pixiv_and(event, tags):
            yield result

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def pixiv_url_all(self, event: AstrMessageEvent):
        """处理url消息事件,判断是否为p站插画链接,并发送图片"""
        async for result in self.illust_handler.pixiv_msg_url(event, event.message_str):
            yield result

    @command("pixiv_specific")
    async def pixiv_specific(self, event: AstrMessageEvent, illust_id: str = ""):
        """根据作品 ID 获取特定作品详情"""
        async for result in self.illust_handler.pixiv_specific(event, illust_id):
            yield result

    @command("pixiv_ranking")
    async def pixiv_ranking(
        self, event: AstrMessageEvent, mode: str = "", date: str = ""
    ):
        """获取 Pixiv 排行榜作品"""
        args = " ".join([x for x in [mode, date] if x])
        async for result in self.illust_handler.pixiv_ranking(event, args):
            yield result

    @command("pixiv_related")
    async def pixiv_related(self, event: AstrMessageEvent, illust_id: str = ""):
        """获取与指定作品相关的其他作品"""
        async for result in self.illust_handler.pixiv_related(event, illust_id):
            yield result

    @command("pixiv_deepsearch")
    async def pixiv_deepsearch(self, event: AstrMessageEvent, tags: str):
        """
        深度搜索 Pixiv 插画，通过翻页获取多页结果
        用法: /pixiv_deepsearch <标签1>,<标签2>,...
        注意: 翻页深度由配置中的 deep_search_depth 参数控制
        """
        async for result in self.illust_handler.pixiv_deepsearch(event, tags):
            yield result

    @command("pixiv_illust_comments")
    async def pixiv_illust_comments(
        self, event: AstrMessageEvent, illust_id: str = "", offset: str = ""
    ):
        """获取指定作品的评论"""
        async for result in self.illust_handler.pixiv_illust_comments(
            event, illust_id, offset
        ):
            yield result

    @command("pixiv_showcase_article")
    async def pixiv_showcase_article(
        self, event: AstrMessageEvent, showcase_id: str = ""
    ):
        """获取特辑详情"""
        async for result in self.illust_handler.pixiv_showcase_article(
            event, showcase_id
        ):
            yield result

    # ----用户类

    @command("pixiv_user_search")
    async def pixiv_user_search(self, event: AstrMessageEvent, username: str = ""):
        """搜索 Pixiv 用户"""
        async for result in self.user_handler.pixiv_user_search(event, username):
            yield result

    @command("pixiv_user_detail")
    async def pixiv_user_detail(self, event: AstrMessageEvent, user_id: str = ""):
        """获取 Pixiv 用户详情"""
        async for result in self.user_handler.pixiv_user_detail(event, user_id):
            yield result

    @command("pixiv_user_illusts")
    async def pixiv_user_illusts(self, event: AstrMessageEvent, user_id: str = ""):
        """获取指定用户的作品"""
        async for result in self.user_handler.pixiv_user_illusts(event, user_id):
            yield result

    # ----订阅类

    @command("pixiv_subscribe_add")
    async def pixiv_subscribe_add(self, event: AstrMessageEvent, artist_id: str = ""):
        """订阅画师"""
        async for result in self.subscribe_handler.pixiv_subscribe_add(
            event, artist_id
        ):
            yield result

    @command("pixiv_subscribe_remove")
    async def pixiv_subscribe_remove(
        self, event: AstrMessageEvent, artist_id: str = ""
    ):
        """取消订阅画师"""
        async for result in self.subscribe_handler.pixiv_subscribe_remove(
            event, artist_id
        ):
            yield result

    @command("pixiv_subscribe_list")
    async def pixiv_subscribe_list(self, event: AstrMessageEvent):
        """查看当前订阅列表"""
        async for result in self.subscribe_handler.pixiv_subscribe_list(event):
            yield result

    @command("pixiv_help")
    async def pixiv_help(self, event: AstrMessageEvent, args: str = ""):
        """生成并返回帮助信息"""

        help_text = get_help_message("pixiv_help", "帮助消息加载失败，请检查配置文件。")
        yield event.plain_result(help_text)

    # ----杂项类
    @command("pixiv_trending_tags")
    async def pixiv_trending_tags(self, event: AstrMessageEvent):
        """获取 Pixiv 插画趋势标签"""
        async for result in self.misc_handler.pixiv_trending_tags(event):
            yield result

    @command("pixiv_ai_show_settings")
    async def pixiv_ai_show_settings(self, event: AstrMessageEvent, setting: str = ""):
        """设置是否展示AI生成作品"""
        async for result in self.misc_handler.pixiv_ai_show_settings(event, setting):
            yield result

    @command("pixiv_config")
    async def config_command(
        self, event: AstrMessageEvent, arg1: str = "", arg2: str = ""
    ):
        """查看或动态设置 Pixiv 插件参数（除 refresh_token）。"""
        enabled = self.pixiv_config.subscription_enabled
        result = await self.config_manager.handle_config_command(event, arg1, arg2)
        if enabled != self.pixiv_config.subscription_enabled:
            await self._apply_subscription_setting()
        if result:
            yield event.plain_result(result)

    @command("pixiv_hot")
    async def pixiv_hot(
        self,
        event: AstrMessageEvent,
        tag: str = "",
        duration: str = "",
        pages: str = "",
    ):
        """按热度（收藏数）搜索作品"""
        async for result in self.illust_handler.pixiv_hot(event, tag, duration, pages):
            yield result

    async def terminate(self):
        """插件终止时调用的清理函数"""
        logger.info("Pixiv 搜索插件正在停用...")
        # 停止订阅服务
        if self.sub_service:
            await self.sub_service.stop()
        # 取消后台刷新任务
        await self.client_wrapper.stop_refresh_task()

        logger.info("Pixiv 搜索插件已停用。")
