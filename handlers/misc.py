from astrbot.api.event import AstrMessageEvent
from astrbot.api import logger
from ..infra.help import get_help_message


class MiscHandler:
    """
    Pixiv 杂项功能处理器
    负责处理 Pixiv 插画趋势标签获取和 AI 作品显示设置等功能
    """

    def __init__(self, client_wrapper, pixiv_config):
        self.client_wrapper = client_wrapper
        self.client = client_wrapper.client_api
        self.pixiv_config = pixiv_config

    async def pixiv_trending_tags(self, event: AstrMessageEvent):
        """获取 Pixiv 插画趋势标签"""
        logger.info("Pixiv 插件：正在获取插画趋势标签...")

        # 验证是否已认证 (调用 wrapper)
        if not await self.client_wrapper.authenticate():
            yield event.plain_result(self.pixiv_config.get_auth_error_message())
            return

        try:
            # 调用 API (调用 wrapper)
            result = await self.client_wrapper.call_pixiv_api(
                self.client.trending_tags_illust, filter="for_ios"
            )

            if not result or not result.trend_tags:
                yield event.plain_result("未能获取到趋势标签，可能是 API 暂无数据。")
                return

            # 格式化标签信息
            tags_list = []
            for tag_info in result.trend_tags:
                tag_name = tag_info.get("tag", "未知标签")
                translated_name = tag_info.get("translated_name")
                if translated_name and translated_name != tag_name:
                    tags_list.append(f"- {tag_name} ({translated_name})")
                else:
                    tags_list.append(f"- {tag_name}")

            if not tags_list:
                yield event.plain_result("未能解析任何趋势标签。")
                return

            # 构建最终消息
            message = "# Pixiv 插画趋势标签\n\n"
            message += "\n".join(tags_list)

            yield event.plain_result(message)

        except Exception as e:
            logger.error(f"Pixiv 插件：获取趋势标签时发生错误 - {e}")
            yield event.plain_result(f"获取趋势标签时发生错误: {str(e)}")

    async def pixiv_ai_show_settings(self, event: AstrMessageEvent, setting: str = ""):
        """设置是否展示AI生成作品"""
        # 检查是否为帮助请求
        if not setting.strip() or setting.strip().lower() == "help":
            help_text = get_help_message(
                "pixiv_ai_show_settings", "AI作品设置帮助消息加载失败，请检查配置文件。"
            )
            yield event.plain_result(help_text)
            return

        if not event.is_admin():
            yield event.plain_result("只有 AstrBot 管理员可以修改 Pixiv 账号设置。")
            return

        value = setting.lower()
        if value not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
            yield event.plain_result("请使用 true 或 false。")
            return

        show = value in {"true", "1", "yes", "on"}
        if not await self.client_wrapper.authenticate():
            yield event.plain_result(self.pixiv_config.get_auth_error_message())
            return
        try:
            result = await self.client_wrapper.call_pixiv_api(
                self.client.user_edit_ai_show_settings,
                setting="true" if show else "false",
            )
            if result is None or getattr(result, "error", None):
                yield event.plain_result("Pixiv 未确认设置成功，请稍后重试。")
                return
        except Exception as exc:
            logger.warning(f"更新 Pixiv 账号设置失败（{type(exc).__name__}）")
            yield event.plain_result("Pixiv 未确认设置成功，请稍后重试。")
            return

        mode = "显示 AI 作品" if show else "过滤 AI 作品"
        try:
            self.pixiv_config.save_option("ai_filter_mode", mode)
        except Exception as exc:
            logger.warning(f"保存本地 AI 作品设置失败（{type(exc).__name__}）")
            yield event.plain_result(
                "Pixiv 已更新，本地配置保存失败。请在 AstrBot WebUI 中检查 AI 作品过滤设置。"
            )
            return
        yield event.plain_result(f"Pixiv 与本地配置已更新为{mode}。")
