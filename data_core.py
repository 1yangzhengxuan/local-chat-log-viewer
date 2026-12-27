"""纯数据层：扫描导出 Markdown、解析消息与会话、读取防撤回镜像。"""

import os
import re
import glob
import time
import sqlite3
from pathlib import Path

import config

EXPORT_ROOT = config.EXPORT_ROOT
RECALL_DB = config.RECALL_DB
LEGACY_RECALL_DB = config.LEGACY_RECALL_DB
EMOJI_DIR = os.path.join(EXPORT_ROOT, "_媒体文件", "表情")


ts_pat = re.compile(r"\[(\d{4}-\d{2}-\d{2}) \d{2}:\d{2}:\d{2}\]")
full_ts_pat = re.compile(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]")
chat_pat = re.compile(r"账号/ID[：:]\s*`([^`]+)`")
title_pat = re.compile(r"^#\s*(.+)$", re.M)
msg_pat = re.compile(r"^`?\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]`\s*\*\*(.+?)\*\*：(.*)$")
media_pat = re.compile(r"\((_媒体文件[\\/][^\n)]+)\)")
link_pat = re.compile("|".join(re.escape(k) for k in (
    "[链接分享]", "[文件]", "[网页链接]", "[小程序]", "[音乐分享]",
    "[微信转账]", "[合并转发]", "[群接龙]", "[引用消息]", "[动图", "[GIF",
)))

_chat_name_index = {}
_BUILD_CACHE = {"sig": None, "data": None}


def classify(line):
    if "🖼" in line or "[图片]" in line: return "图片"
    if "😀" in line or "[动画表情]" in line or line.startswith("[表情|"): return "表情"
    if "🎬" in line or "[视频]" in line: return "视频"
    if "🎤" in line or "[语音]" in line: return "语音"
    if "📞" in line or "[通话]" in line: return "通话"
    if "📍" in line: return "位置"
    if "🧧" in line: return "红包"
    if "👤" in line or "[名片]" in line: return "名片"
    if link_pat.search(line): return "链接/文件"
    return "文本"


def _data_signature():
    sig = []
    with os.scandir(EXPORT_ROOT) as it:
        for e in it:
            if e.name.endswith(".md") and e.is_file(follow_symlinks=False):
                try:
                    st = e.stat(follow_symlinks=False)
                    sig.append((e.path, st.st_mtime_ns, st.st_size))
                except OSError:
                    continue
    media_root = os.path.join(EXPORT_ROOT, "_媒体文件")
    if os.path.isdir(media_root):
        stack = [media_root]
        while stack:
            cur = stack.pop()
            with os.scandir(cur) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    else:
                        try:
                            st = e.stat(follow_symlinks=False)
                            sig.append((e.path, st.st_mtime_ns, st.st_size))
                        except OSError:
                            continue
    return tuple(sig)


def build_data(force=False):
    sig = _data_signature()
    if not force and _BUILD_CACHE["sig"] == sig and _BUILD_CACHE["data"] is not None:
        return _BUILD_CACHE["data"]

    types, timeline, sessions = {}, {}, []
    total = calls = voice = trans = 0
    latest = ""

    for p in glob.glob(os.path.join(EXPORT_ROOT, "*.md")):
        name = os.path.basename(p)[:-3]
        if name in ("_总报告", "_公众号消息"):
            continue
        try:
            with open(p, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except Exception:
            continue

        head = "\n".join(lines[:32])
        cm = chat_pat.search(head)
        if cm:
            tm = title_pat.search(head)
            if tm:
                _chat_name_index[cm.group(1)] = tm.group(1).strip()

        cnt = 0
        for ln in lines:
            m = full_ts_pat.search(ln)
            if not m:
                continue
            t = m.group(1)
            if t > latest:
                latest = t
            kind = classify(ln)
            types[kind] = types.get(kind, 0) + 1
            month = t[:7]
            timeline[month] = timeline.get(month, 0) + 1
            cnt += 1
            total += 1
            if kind == "通话":
                calls += 1
            elif kind == "语音":
                voice += 1
            if "转写" in ln:
                trans += 1
        if cnt:
            sessions.append({"name": name, "count": cnt, "file": os.path.basename(p)})

    media_files = sum(len(fs) for _, _, fs in os.walk(os.path.join(EXPORT_ROOT, "_媒体文件")))
    data = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "overview": {"messages": total, "sessions": len(sessions),
                     "media_files": media_files, "calls": calls, "voice": voice,
                     "transcriptions": trans},
        "types": dict(sorted(types.items(), key=lambda x: -x[1])),
        "timeline": dict(sorted(timeline.items())),
        "top_sessions": sorted(sessions, key=lambda x: -x["count"])[:15],
        "sessions": sorted(sessions, key=lambda x: -x["count"]),
        "source": EXPORT_ROOT,
        "latest_message": latest,
    }
    _BUILD_CACHE["sig"] = sig
    _BUILD_CACHE["data"] = data
    _cache_chat_names.clear()
    global _cache_avatars
    _cache_avatars = None
    return data


_cache_chat_names = {}


def sender_name(wxid):
    if not wxid:
        return ""
    return _chat_name_index.get(wxid) or wxid


def chat_name(chat):
    if not chat:
        return "未知会话"
    if chat in _cache_chat_names:
        return _cache_chat_names[chat]
    name = _chat_name_index.get(chat)
    if not name:
        name = chat
        for p in glob.glob(os.path.join(EXPORT_ROOT, "*.md")):
            try:
                with open(p, encoding="utf-8") as f:
                    head = f.read(512)
            except Exception:
                continue
            m = chat_pat.search(head)
            if m and m.group(1) == chat:
                title = title_pat.search(head)
                if title:
                    name = title.group(1).strip()
                break
    _cache_chat_names[chat] = name
    return name


def recall_db_path():
    for p in (RECALL_DB, LEGACY_RECALL_DB):
        if p and os.path.isfile(p):
            return p
    return None


def _ro_uri(path):
    return Path(path).as_uri() + "?mode=ro"


def clean_recall_text(raw):
    s = str(raw or "").strip()
    sender = ""
    m = re.match(r"^([\w.@-]+):\s*\n", s)
    if m:
        sender = m.group(1)
        s = s[m.end():]

    if "<msg" in s or "<?xml" in s:
        try:
            import xml.etree.ElementTree as ET
            root = ET.fromstring(s)
        except Exception:
            root = None
        if root is not None:
            app = root.find("appmsg")
            if app is not None:
                title = (app.findtext("title") or "").strip()
                return sender, ("[链接] " + title) if title else "[卡片消息]"
            for tag, label in (("img", "[图片]"), ("emoji", "[表情]"),
                               ("voicemsg", "[语音]"), ("videomsg", "[视频]")):
                if root.find(tag) is not None:
                    return sender, label
            ref = root.find(".//refermsg/content")
            if ref is not None and ref.text:
                return sender, "[引用] " + clean_recall_text(ref.text)[1][:100]
            return sender, "[非文本消息]"

        title = re.search(r"<title>(.*?)</title>", s, re.S)
        if title:
            return sender, "[链接] " + re.sub(r"<[^>]+>", "", title.group(1)).strip()
        for token, label in (("<img", "[图片]"), ("<emoji", "[表情]"),
                             ("<voicemsg", "[语音]"), ("<videomsg", "[视频]")):
            if token in s:
                return sender, label
        return sender, "[非文本消息]"

    s = re.sub(r"[ \t]+", " ", s)
    return sender, s.strip()


def recall_snapshot():
    path = recall_db_path()
    if not path:
        return {"ok": False, "error": "防撤回镜像库尚未创建（运行导出 GUI 并等待微信在线监听写入）",
                "db_path": RECALL_DB}
    try:
        conn = sqlite3.connect(_ro_uri(path), uri=True)
        m = conn.execute("SELECT COUNT(*) FROM mirror").fetchone()[0]
        ev = conn.execute("SELECT COUNT(*) FROM recall_events").fetchone()[0]
        s = conn.execute("SELECT COUNT(DISTINCT chat) FROM mirror").fetchone()[0]
        rows = conn.execute(
            "SELECT chat, create_time, content "
            "FROM mirror WHERE create_time IS NOT NULL "
            "ORDER BY create_time DESC LIMIT 6").fetchall()
        rev = conn.execute(
            "SELECT chat, revoke_time, original_content "
            "FROM recall_events WHERE revoke_time IS NOT NULL "
            "ORDER BY revoke_time DESC LIMIT 3").fetchall()
        conn.close()
        def pack(row):
            sender, text = clean_recall_text(row[2])
            return {"chat": row[0], "t": row[1], "sender": sender,
                    "revoker": sender, "text": text}

        return {"ok": True, "mirror": m, "sessions": s, "revoked": ev,
                "recent": [pack(r) for r in rows],
                "revocations": [pack(r) for r in rev],
                "db_path": path, "now": int(time.time())}
    except Exception as e:
        return {"ok": False, "error": str(e), "db_path": path}


def session_recalls(file):
    fp = os.path.join(EXPORT_ROOT, os.path.basename(file))
    chat = ""
    try:
        with open(fp, encoding="utf-8") as f:
            m = chat_pat.search(f.read(4096))
        if m:
            chat = m.group(1)
    except Exception as _e:
        app_log.log.warning('data_core.py: 忽略异常 %%s', _e)
    path = recall_db_path()
    if not path or not chat:
        return {"ok": False, "chat": chat, "items": [],
                "error": "" if path else "镜像库尚未创建"}
    try:
        conn = sqlite3.connect(_ro_uri(path), uri=True)
        rows = conn.execute(
            "SELECT revoke_time, revoker, original_content, original_media_path "
            "FROM recall_events WHERE chat=? ORDER BY revoke_time DESC LIMIT 100", (chat,)).fetchall()
        conn.close()
    except Exception as e:
        return {"ok": False, "chat": chat, "items": [], "error": str(e)}
    items = []
    for r in rows:
        sender, text = clean_recall_text(r[2])
        items.append({"t": r[0], "revoker": r[1] or sender,
                      "sender": sender, "text": text, "media": r[3]})
    return {"ok": True, "chat": chat, "items": items}


def read_session(file):
    fp = os.path.join(EXPORT_ROOT, os.path.basename(file))
    with open(fp, encoding="utf-8") as f:
        return f.read()


HEADER_PREFIXES = ("# ", "- 账号/ID", "- 消息数", "- 时间范围")
LAST_PARSE_DROPS = 0


def parse_session(text):
    """解析会话 Markdown，返回 [(时间戳, 发送者, 正文, 媒体), ...]。

    头部元数据与空行按预期跳过；其它无法识别的非空行计入 LAST_PARSE_DROPS
    并写日志，避免格式变化时静默丢数据。
    """
    global LAST_PARSE_DROPS
    out = []
    dropped = []
    for ln in text.splitlines():
        s = ln.strip()
        m = msg_pat.match(ln)
        if m:
            body = m.group(3)
            media = ""
            mm = media_pat.search(body)
            if mm:
                media = mm.group(0)[1:-1].replace("\\", "/")
                body = media_pat.sub("", body).strip()
            out.append((m.group(1), m.group(2), body, media))
            continue
        if not s or s == "---" or s.startswith(HEADER_PREFIXES):
            continue
        dropped.append(s[:120])
    LAST_PARSE_DROPS = len(dropped)
    if dropped:
        import app_log
        app_log.init()
        app_log.log.warning("parse_session 丢弃 %d 行无法识别内容: %s",
                            len(dropped), dropped[:3])
    return out


def media_path(rel):
    if not rel:
        return ""
    root = os.path.abspath(EXPORT_ROOT)
    p = os.path.abspath(os.path.join(root, rel.replace("/", os.sep)))
    if p != root and not p.startswith(root + os.sep):
        return ""
    return p


def emoji_media_path(md5):
    if not md5:
        return ""
    for ext in (".gif", ".png", ".jpg", ".jpeg", ".webp"):
        p = os.path.join(EMOJI_DIR, md5.lower() + ext)
        if os.path.isfile(p):
            return p
    return ""


def split_quote(text):
    s = str(text or "")
    if s.startswith("〔引用|"):
        end = s.find("〕")
        start = 4
    elif s.startswith("[引用|"):
        end = s.find("]")
        start = 4
    else:
        return "", "", s
    if end < 0:
        return "", "", s
    parts = s[start:end].split("|", 2)
    who = parts[0] if parts else ""
    orig = parts[1] if len(parts) > 1 else ""
    body = s[end + 1:]
    return who, orig, body


AVATAR_DIR = os.path.join(config.DATA_DIR, "头像")
_cache_avatars = None


def avatar_for(name_or_id):
    global _cache_avatars
    if _cache_avatars is None:
        _cache_avatars = {}
        if os.path.isdir(AVATAR_DIR):
            for fn in os.listdir(AVATAR_DIR):
                _cache_avatars[os.path.splitext(fn)[0]] = os.path.join(AVATAR_DIR, fn)
        for p in glob.glob(os.path.join(EXPORT_ROOT, "*.md")):
            try:
                head = open(p, encoding="utf-8").read(512)
            except Exception:
                continue
            m = chat_pat.search(head)
            if not m:
                continue
            uid = m.group(1)
            title = re.search(r"^#\s*(.+)$", head, re.M)
            display = title.group(1).strip() if title else ""
            for key in (uid, display):
                if key and key in _cache_avatars:
                    _cache_avatars.setdefault(display or uid, _cache_avatars[key])
    if not name_or_id:
        return ""
    if name_or_id == "我":
        own = getattr(config, "WXID", "")
        return _cache_avatars.get(own, "") if own else ""
    return _cache_avatars.get(name_or_id, "")


def fmt_time(ts):
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))
    except Exception:
        return str(ts)


def brief(text, limit=80):
    s = str(text or "").strip()
    if not s:
        return "（非文本消息）"
    if s.startswith("<?xml") or s.startswith("<msg") or "<" in s[:20]:
        title = re.search(r"<title[^>]*>(.*?)</title>", s, re.S)
        if title:
            s = "[链接/文件] " + " ".join(title.group(1).split())
        elif "<img" in s:
            s = "[图片]"
        elif "<emoji" in s:
            s = "[动画表情]"
        elif "<voicemsg" in s or "<voice" in s:
            s = "[语音]"
        elif "<videomsg" in s or "<video" in s:
            s = "[视频]"
        else:
            s = "[消息]"
    s = " ".join(s.split())
    return s[:limit] + ("…" if len(s) > limit else "")


_RUNTIME = {}


def start_recall():
    return {"ok": False, "error": "本程序不提供后台防撤回监听；仅可只读查看已有镜像库"}


def stop_recall():
    try:
        if _RUNTIME.get("listener"):
            _RUNTIME["listener"].stop()
        if _RUNTIME.get("guard"):
            _RUNTIME["guard"].close()
    except Exception as _e:
        app_log.log.warning('data_core.py: 忽略异常 %%s', _e)
    _RUNTIME.clear()
