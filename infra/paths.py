"""插件数据目录定位。"""

from pathlib import Path


def get_plugin_data_dir() -> Path:
    from astrbot.api.star import StarTools

    return StarTools.get_data_dir("pixiv_search")
