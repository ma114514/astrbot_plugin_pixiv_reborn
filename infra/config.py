import os
import shutil
import asyncio
from astrbot.api import logger
from pathlib import Path
from typing import Dict, Any
from dataclasses import dataclass


async def clean_temp_dir(temp_dir: Path, max_files: int = 20) -> None:
    """
    异步清理临时目录，保持文件数量在指定限制内。

    Args:
        temp_dir: 要清理的目录的 Path 对象。
        max_files: 最大保留文件数量。
    """
    if not temp_dir.exists():
        return

    try:
        # 使用 asyncio.to_thread 进行异步文件操作
        entries = await asyncio.to_thread(_get_temp_entries, temp_dir)

        if len(entries) > max_files:
            # 按创建时间排序，删除最旧的文件
            entries_to_delete = await asyncio.to_thread(_sort_files_by_ctime, entries)
            num_to_delete = len(entries_to_delete) - max_files

            for i in range(num_to_delete):
                target = entries_to_delete[i]
                try:
                    if os.path.isdir(target):
                        await asyncio.to_thread(shutil.rmtree, target, True)
                    else:
                        await asyncio.to_thread(os.remove, target)
                    logger.debug(f"[PixivPlugin] 已删除临时项: {target}")
                except OSError as e:
                    logger.warning(f"[PixivPlugin] 删除临时项失败: {target}，原因: {e}")

            logger.info(
                f"[PixivPlugin] 临时目录清理完成，删除了 {num_to_delete} 个条目"
            )

    except Exception as e:
        logger.error(f"[PixivPlugin] 清理临时目录时发生错误: {e}", exc_info=True)


def _get_temp_entries(temp_dir: Path) -> list[str]:
    """获取临时目录中的所有条目路径（文件和目录）。"""
    return [str(f) for f in temp_dir.iterdir()]


def _sort_files_by_ctime(files: list[str]) -> list[str]:
    """按创建时间排序文件列表"""
    return sorted(files, key=lambda x: os.path.getctime(x))


async def smart_clean_temp_dir(
    temp_dir: Path, probability: float = 0.1, max_files: int = 20
) -> None:
    """
    智能清理临时目录，使用概率性触发以减少频繁的文件系统操作。

    Args:
        temp_dir: 要清理的目录的 Path 对象。
        probability: 触发清理的概率 (0.0-1.0)。
        max_files: 最大保留文件数量。
    """
    import random

    if random.random() < probability:
        await clean_temp_dir(temp_dir, max_files)


@dataclass
class PixivConfig:
    """Pixiv 插件配置管理类"""

    def __init__(self, config: Dict[str, Any]):
        """初始化配置"""
        self.config = config
        self._load_config()

    def _get_int(self, key: str, default: int) -> int:
        """读取整数配置，非法值回退默认。"""
        try:
            return int(self.config.get(key, default) or default)
        except (TypeError, ValueError):
            return default

    def _load_config(self):
        """加载配置项"""
        self.proxy = self.config.get("proxy", "").strip()
        self.refresh_token = self.config.get("refresh_token", "")
        self.return_count = self.config.get("return_count", 1)
        self.r18_mode = self.config.get("r18_mode", "过滤 R18")
        self.filter_r18g_only = self.config.get("filter_r18g_only", False)
        self.ai_filter_mode = self.config.get("ai_filter_mode", "显示 AI 作品")
        self.ai_detection_mode = self.config.get("ai_detection_mode", "field_or_tag")
        keywords = self.config.get("excluded_keywords", [])
        self.excluded_keywords = (
            tuple(
                dict.fromkeys(
                    keyword.strip().casefold()
                    for keyword in keywords
                    if isinstance(keyword, str) and keyword.strip()
                )
            )
            if isinstance(keywords, list)
            else ()
        )
        self.min_bookmarks = self.config.get("min_bookmarks", 0)
        self.min_views = self.config.get("min_views", 0)
        self.min_likes = self.config.get("min_likes", 0)
        self.pixiv_urlsearch_enabled = self.config.get("pixiv_urlsearch_enabled", True)
        self.show_filter_result = self.config.get("show_filter_result", True)
        self.single_response_mode = self.config.get("single_response_mode", True)
        self.show_details = self.config.get("show_details", True)
        self.deep_search_depth = self.config.get("deep_search_depth", 3)
        self.forward_threshold = self.config.get("forward_threshold", False)
        raw_send_method = (
            str(self.config.get("image_send_method", "") or "").strip().lower()
        )
        self.image_send_method = (
            raw_send_method if raw_send_method in {"url", "file", "byte"} else "url"
        )
        self.image_quality = self.config.get("image_quality", "medium")
        # 本地 PIL 压缩：仅在 image_send_method 为 file/byte 时生效
        self.pil_compress_quality = self.config.get("pil_compress_quality", 100)
        self.pil_compress_target_kb = self.config.get("pil_compress_target_kb", 0)
        self.refresh_interval = self.config.get("refresh_token_interval_minutes", 180)
        self.subscription_enabled = self.config.get("subscription_enabled", True)
        self.subscription_force_forward = self.config.get(
            "subscription_force_forward", True
        )
        self.subscription_max_pages = self._get_int("subscription_max_pages", 0)
        self.subscription_check_interval_minutes = self.config.get(
            "subscription_check_interval_minutes", 30
        )
        self.image_proxy_host = self.config.get("image_proxy_host", "i.pixiv.re")
        self.use_image_proxy = self.config.get("use_image_proxy", True)
        self.api_proxy_host = self.config.get("api_proxy_host", "").strip()

    def get_auth_error_message(self) -> str:
        """获取认证错误消息"""
        return "Pixiv 认证失败，请检查代理和 Refresh Token 后重试。"

    def get_config_info(self) -> str:
        """获取配置信息字符串"""
        effective_proxy = (
            self.proxy
            or os.getenv("HTTPS_PROXY", "").strip()
            or os.getenv("https_proxy", "").strip()
            or os.getenv("HTTP_PROXY", "").strip()
            or os.getenv("http_proxy", "").strip()
        )
        return (
            f"refresh_token={'已设置' if self.refresh_token else '未设置'}, "
            f"return_count={self.return_count}, r18_mode='{self.r18_mode}', "
            f"filter_r18g_only={self.filter_r18g_only}, "
            f"single_response_mode={self.single_response_mode}, "
            f"ai_filter_mode='{self.ai_filter_mode}', "
            f"ai_detection_mode='{self.ai_detection_mode}', "
            f"min_bookmarks={self.min_bookmarks}, min_views={self.min_views}, min_likes={self.min_likes}, "
            f"show_details={self.show_details}, "
            f"refresh_interval={self.refresh_interval} 分钟, "
            f"subscription_enabled={self.subscription_enabled}, "
            f"subscription_force_forward={self.subscription_force_forward}, "
            f"subscription_max_pages={self.subscription_max_pages}, "
            f"proxy={'已设置' if effective_proxy else '未设置'}"
        )

    def get_requests_kwargs(self) -> Dict[str, Any]:
        """获取请求参数"""
        kwargs = {}
        if self.proxy:
            kwargs["proxies"] = {"http": self.proxy, "https": self.proxy}
        return kwargs

    def save_option(self, key: str, value: Any) -> None:
        """先写入宿主，成功后再让过滤和订阅逻辑使用新值。"""
        had_key = key in self.config
        previous = self.config.get(key)
        self.config[key] = value
        try:
            self.config.save_config()
        except Exception:
            if had_key:
                self.config[key] = previous
            else:
                del self.config[key]
            raise
        setattr(self, key, value)


class PixivConfigManager:
    """Pixiv 配置管理器，用于动态配置"""

    def __init__(self, config: PixivConfig):
        self.config = config
        self.schema = {
            "r18_mode": {"type": "enum", "choices": ["过滤 R18", "允许 R18", "仅 R18"]},
            "filter_r18g_only": {"type": "bool"},
            "ai_filter_mode": {
                "type": "enum",
                "choices": ["显示 AI 作品", "过滤 AI 作品", "仅 AI 作品"],
            },
            "ai_detection_mode": {
                "type": "enum",
                "choices": ["field_or_tag", "field_only", "tag_only"],
            },
            "min_bookmarks": {"type": "int", "min": 0, "max": 100000000},
            "min_views": {"type": "int", "min": 0, "max": 100000000},
            "min_likes": {"type": "int", "min": 0, "max": 100000000},
            "return_count": {"type": "int", "min": 1, "max": 10},
            "show_filter_result": {"type": "bool"},
            "single_response_mode": {"type": "bool"},
            "show_details": {"type": "bool"},
            "deep_search_depth": {"type": "int", "min": -1, "max": 50},
            "forward_threshold": {"type": "bool"},
            "image_quality": {
                "type": "enum",
                "choices": ["original", "large", "medium"],
            },
            "pil_compress_quality": {"type": "int", "min": 1, "max": 100},
            "pil_compress_target_kb": {"type": "int", "min": 0, "max": 20480},
            "subscription_enabled": {"type": "bool"},
            "subscription_force_forward": {"type": "bool"},
            "subscription_max_pages": {"type": "int", "min": 0, "max": 200},
            "image_send_method": {
                "type": "enum",
                "choices": ["url", "file", "byte"],
            },
        }

    def get_help_text(self) -> str:
        """获取帮助文本"""
        try:
            from .help import get_help_message

            return get_help_message("pixiv_config", "配置帮助信息未找到")
        except ImportError:
            return "# Pixiv 配置命令帮助\n\n配置帮助信息加载失败，请检查帮助文件。"

    def get_current_config(self) -> Dict[str, Any]:
        """聊天只展示可公开的配置项。令牌、代理等仅通过 WebUI 管理。"""
        return {key: getattr(self.config, key) for key in self.schema}

    def validate_and_set_config(self, key: str, value: str) -> str:
        option = self.schema.get(key)
        if not option:
            return "此参数无法在聊天中设置，请在 AstrBot WebUI 中管理。"
        kind = option["type"]
        if kind == "enum":
            choices = {item.replace(" ", "_"): item for item in option["choices"]}
            value = choices.get(value, value)
            if value not in option["choices"]:
                return f"参数值无效，可选值为 {', '.join(choices)}。"
            parsed = value
        elif kind == "bool":
            flag = value.lower()
            if flag not in {"true", "false", "yes", "no", "1", "0", "on", "off"}:
                return "请使用 true 或 false。"
            parsed = flag in {"true", "yes", "1", "on"}
        elif kind == "int":
            try:
                parsed = int(value)
            except ValueError:
                return f"{key} 必须是整数。"
            if not option["min"] <= parsed <= option["max"]:
                return f"{key} 的范围为 {option['min']} 到 {option['max']}。"
        else:
            return "无法识别此参数的类型。"
        try:
            self.config.save_option(key, parsed)
        except Exception as exc:
            logger.warning(f"保存 Pixiv 配置 {key} 失败（{type(exc).__name__}）")
            return "配置保存失败，请检查文件权限和存储空间后重试。"
        return f"{key} 已更新为 {parsed}。"

    def get_param_info(self, key: str) -> str:
        option = self.schema.get(key)
        if not option:
            return "此参数无法在聊天中查看。发送 /pixiv_config show 查看可用参数。"
        if option["type"] == "enum":
            values = ", ".join(item.replace(" ", "_") for item in option["choices"])
        elif option["type"] == "bool":
            values = "true, false"
        else:
            values = f"{option['min']} 到 {option['max']}"
        return f"{key} 当前值为 {getattr(self.config, key)}。可选值为 {values}。"

    async def handle_config_command(self, event, arg1: str = "", arg2: str = ""):
        """处理配置命令"""
        args = []
        if arg1:
            args.append(arg1)
        if arg2:
            args.append(arg2)

        if not args or (args and args[0].strip().lower() == "help"):
            return self.get_help_text()

        if args[0].strip().lower() == "show":
            current = self.get_current_config()
            msg = "# 当前 Pixiv 配置\n"
            for k, v in current.items():
                msg += f"{k}: {v}\n"
            return msg

        # 1参数：显示某项及可选项
        key = args[0]
        if len(args) == 1:
            return self.get_param_info(key)

        if not event.is_admin():
            return "只有 AstrBot 管理员可以修改插件配置。"
        return self.validate_and_set_config(key, args[1])
