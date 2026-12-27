"""聊天消息行的结构化协议。

所有在后台构建、传给 ChatView 渲染的消息行都使用 MessageRow，
禁止再用裸下标（it[7] 等）访问字段，避免字段顺序调整导致全链路静默错位。
"""
from typing import NamedTuple


class MessageRow(NamedTuple):
    """一条待渲染消息。

    字段：
        show_day:   日期分隔标题，仅在该天首条消息有值，否则空串
        show_time:  时:分，仅与上一条不同分钟时有值，否则空串
        sender:     显示名；自己/系统消息为空串（靠 mine/is_system 区分）
        text:       正文（已去引用前缀、截断、清理表情标记）
        mine:       是否为自己发送
        media:      媒体相对路径（_媒体文件/...），空串表示无媒体
        is_recall:  是否为撤回复原消息
        kind:       渲染类型：normal / system / quote / emoji / recall
        qwho:       引用消息发送者，仅 kind=quote 时有值
        qorig:      引用原文，仅 kind=quote 时有值
        ts:         完整时间戳 YYYY-MM-DD HH:MM:SS，用于明文 TXT 行号定位
    """
    show_day: str = ""
    show_time: str = ""
    sender: str = ""
    text: str = ""
    mine: bool = False
    media: str = ""
    is_recall: bool = False
    kind: str = "normal"
    qwho: str = ""
    qorig: str = ""
    ts: str = ""


def as_row(it):
    """Deprecated: 仅用于兼容旧 11 元组测试；生产路径一律产出 MessageRow。

    新代码禁止依赖本函数的按位置填充行为，直接用 MessageRow 构造。
    """
    if isinstance(it, MessageRow):
        return it
    seq = list(it)
    fields = MessageRow._fields
    return MessageRow(**{name: (seq[i] if i < len(seq) else MessageRow().__getattribute__(name))
                         for i, name in enumerate(fields)})
