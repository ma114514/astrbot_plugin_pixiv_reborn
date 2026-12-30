"""画师订阅的 SQLite 存储。每次更新都核对会话、画师和上一条已提交进度。"""

from pathlib import Path

import peewee as pw
from astrbot.api import logger

from ..services.artist_feed import EMPTY_BASELINE, PENDING_BASELINE
from .paths import get_plugin_data_dir

db = pw.SqliteDatabase(None)


class Subscription(pw.Model):
    chat_id = pw.CharField()
    session_id = pw.TextField()
    sub_type = pw.CharField()
    target_id = pw.CharField()
    target_name = pw.CharField(null=True)
    last_notified_illust_id = pw.BigIntegerField(default=PENDING_BASELINE)

    class Meta:
        database = db
        primary_key = pw.CompositeKey("chat_id", "sub_type", "target_id")


def initialize_database(db_path: str | Path | None = None) -> None:
    target = Path(db_path) if db_path else get_plugin_data_dir() / "subscriptions.db"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not db.is_closed():
        db.close()
    db.init(str(target))
    with db.connection_context():
        db.create_tables([Subscription])
        # 在启用轮询之前确认所有必需列均存在，异常时保留原库。
        Subscription.select().limit(1).execute()


def _artist(session_id: str, target_id: str):
    return (
        (Subscription.session_id == session_id)
        & (Subscription.sub_type == "artist")
        & (Subscription.target_id == target_id)
    )


def add_subscription(
    session_id: str,
    target_id: str,
    target_name: str,
    initial_illust_id: int,
) -> tuple[bool, str]:
    """在当前会话中添加订阅，重复添加保留原进度。"""
    try:
        with db.connection_context(), db.atomic("IMMEDIATE"):
            if Subscription.select().where(_artist(session_id, target_id)).exists():
                return False, f"当前会话已订阅画师 {target_name}。"
            Subscription.create(
                # 群号和私聊用户号可能相同，主键和投递地址均采用完整会话标识。
                chat_id=session_id,
                session_id=session_id,
                sub_type="artist",
                target_id=target_id,
                target_name=target_name,
                last_notified_illust_id=initial_illust_id,
            )
    except pw.PeeweeException:
        logger.exception("保存画师订阅失败")
        return False, "未能保存订阅，请检查数据库后重试。"
    if initial_illust_id == PENDING_BASELINE:
        return (
            True,
            f"已订阅画师 {target_name}，暂未取得作品列表。首次查询成功时只记录起点。",
        )
    if initial_illust_id == EMPTY_BASELINE:
        return True, f"已订阅画师 {target_name}，目前没有作品。"
    return True, f"已订阅画师 {target_name}，从作品 {initial_illust_id} 之后开始推送。"


def remove_subscription(session_id: str, target_id: str) -> tuple[bool, str]:
    try:
        with db.connection_context():
            removed = (
                Subscription.delete().where(_artist(session_id, target_id)).execute()
            )
        if removed:
            return True, f"已取消订阅画师 {target_id}。"
        return False, f"当前会话未订阅画师 {target_id}。"
    except pw.PeeweeException:
        logger.exception("取消画师订阅失败")
        return False, "未能取消订阅，请检查数据库后重试。"


def list_subscriptions(session_id: str) -> list[Subscription]:
    with db.connection_context():
        return list(
            Subscription.select()
            .where(
                (Subscription.session_id == session_id)
                & (Subscription.sub_type == "artist")
            )
            .order_by(Subscription.target_id)
        )


def get_all_subscriptions() -> list[Subscription]:
    with db.connection_context():
        return list(Subscription.select().where(Subscription.sub_type == "artist"))


def _current(sub: Subscription):
    return (
        _artist(sub.session_id, sub.target_id)
        & (Subscription.chat_id == sub.chat_id)
        & (Subscription.last_notified_illust_id == sub.last_notified_illust_id)
    )


def is_current(sub: Subscription) -> bool:
    with db.connection_context():
        return Subscription.select().where(_current(sub)).exists()


def update_last_notified_id(sub: Subscription, new_id: int) -> bool:
    """发送或过滤一项后立刻提交。写入失败时本轮必须停止。"""
    previous = sub.last_notified_illust_id
    if new_id <= max(0, previous) and not (
        previous == PENDING_BASELINE and new_id == EMPTY_BASELINE
    ):
        return False
    with db.connection_context():
        updated = (
            Subscription.update(last_notified_illust_id=new_id)
            .where(_current(sub))
            .execute()
        )
    if updated != 1:
        return False
    sub.last_notified_illust_id = new_id
    return True
