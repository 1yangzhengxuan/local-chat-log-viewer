# -*- coding: utf-8 -*-
"""从本机微信数据库导出聊天记录到程序的 data 目录。

由 GUI 调用 export_once()；也可命令行运行：python exporter.py
数据目录自动探测，无需配置。
"""
import os
import sys
import re
import time
import datetime
import json
import hashlib

_PROJECT = os.path.dirname(os.path.abspath(__file__))
if _PROJECT not in sys.path:
    sys.path.insert(0, _PROJECT)

import config
from wechatauto.db import WeChatDB


def detect_db_dir():
    """探测微信 4.x 数据目录：环境变量 > 常见位置。"""
    env = os.environ.get("CHATVIEW_WECHAT_DIR")
    if env and os.path.isdir(env):
        return env
    candidates = []
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Tencent", "xwechat")
    if base:
        candidates.append(base)
        candidates.append(os.path.join(base, "xwechat_files"))
    home = os.path.expanduser("~")
    for rel in (("Documents", "xwechat_files"), ("Documents", "WeChat Files")):
        candidates.append(os.path.join(home, *rel))
    for drive in ("D:", "C:", "E:"):
        candidates.append(os.path.join(drive + os.sep, "Documents", "xwechat_files"))
        candidates.append(os.path.join(drive + os.sep, "WeChat Files"))
    for p in candidates:
        if p and os.path.isdir(p):
            return p
    return base or candidates[0]


DB_DIR = detect_db_dir()
OUT_DIR = os.path.join(config.DATA_DIR, "聊天记录")
MEDIA_DIR = os.path.join(OUT_DIR, "_媒体文件")
DOWNLOAD_MEDIA = "--no-media" not in sys.argv
os.makedirs(MEDIA_DIR, exist_ok=True)

MEDIA_SUBDIR = {
    "图片": "图片", "语音": "语音", "视频": "视频", "动画表情": "动画表情",
    "文件/链接/卡片": "文件", "文件": "文件", "链接": "文件",
}
MEDIA_MARK = {"图片": "🖼", "语音": "🎤", "视频": "🎬", "动画表情": "😀",
              "文件/链接/卡片": "📎", "文件": "📎", "链接": "📎"}


STATE_FILE = os.path.join(OUT_DIR, "_export_state.json")


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_atomic(path, text):
    """先写临时文件再替换，面板不会读到写了一半的记录。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def save_state(state):
    write_atomic(STATE_FILE, json.dumps(state, ensure_ascii=False))


def download(md, username, lid, folder, seen):
    """下载单个媒体，返回相对路径。目录只在首次或返回值无效时扫描。"""
    if folder not in seen:
        seen[folder] = set(os.listdir(folder)) if os.path.isdir(folder) else set()
    path = md.download_media(username, lid, save_dir=folder)
    if not (path and os.path.isfile(path)):
        new = (set(os.listdir(folder)) if os.path.isdir(folder) else set()) - seen[folder]
        path = os.path.join(folder, sorted(new)[-1]) if new else None
    if not path:
        return None
    seen[folder].add(os.path.basename(path))
    if path.lower().endswith(".wxgf"):
        jpg = os.path.splitext(path)[0] + ".jpg"
        path = jpg if os.path.isfile(jpg) else path
    return os.path.relpath(path, OUT_DIR)


def safe_name(s, fallback):
    s = "".join(c for c in (s or "") if c not in '\\/:*?"<>|').strip()
    return s or fallback


def fmt_time(t):
    try:
        return datetime.datetime.fromtimestamp(float(t)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return str(t)


def _xml_text(body, tag):
    m = re.search(r"<%s[^>]*>(.*?)</%s>" % (tag, tag), body, re.S)
    if not m:
        return ""
    s = re.sub(r"<[^>]+>", "", m.group(1))
    s = (s.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
          .replace("&quot;", '"').replace("&#39;", "'"))
    return " ".join(s.split())


def _emoji_md5(body):
    m = re.search(r"<emoji\b[^>]*\bmd5=[\"']([0-9a-fA-F]{32})[\"']", body or "")
    return m.group(1).lower() if m else ""


def _emoji_mark(body):
    md5 = _emoji_md5(body)
    return "[表情|%s]" % md5 if md5 else "[动画表情]"


def fmt_content(m, own_wxid):
    """把微信原始正文转成可读文本，模仿聊天界面里的卡片显示。"""
    body = str(m.get("content") or "").strip()
    if not body:
        return ""
    # 群聊正文自带 "wxid_xxx: " 前缀，与发送者重复，去掉
    body = re.sub(r"^(wxid_[A-Za-z0-9_]+|[\w-]+@chatroom):\s*", "", body)
    mtype = m.get("type") or ""
    if mtype == "系统消息":
        plain = " ".join(re.sub(r"<[^>]+>", " ", body).split())
        plain = (plain.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">"))
        return plain[:140] if plain else "系统消息"
    if mtype == "动画表情" or "<emoji" in body[:200]:
        return _emoji_mark(body)

    if body.startswith("<?xml") or body.startswith("<msg"):
        title = _xml_text(body, "title")
        desc = _xml_text(body, "des")
        if "<emoji" in body:
            return _emoji_mark(body)
        if "<voicemsg" in body or "<voice" in body or mtype == "语音":
            return "[语音]"
        if "<videomsg" in body or mtype == "视频":
            return "[视频]"
        if "<img" in body or mtype == "图片":
            return "[图片]"
        if "<refermsg" in body:
            rm = re.search(r"<refermsg[^>]*>(.*?)</refermsg>", body, re.S)
            rbody = rm.group(1) if rm else body
            ref_user = (_xml_text(rbody, "displayname") or _xml_text(rbody, "fromusr")
                        or _xml_text(rbody, "sender"))
            ref = _xml_text(rbody, "content") or _xml_text(rbody, "title")
            if not ref or ref.startswith("<"):
                plain = " ".join(re.sub(r"<[^>]+>", " ", rbody).split())
                ref = plain
            ref_user = re.sub(r"^(wxid_[A-Za-z0-9_]+|[\w-]+@chatroom):\s*", "", ref_user or "")[:24]
            ref = (ref or "[消息]")
            if "&lt;" in ref or "<" in ref:
                un = (ref.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&"))
                if "<img" in un or "<emoji" in un:
                    ref = "[图片]" if "<img" in un else _emoji_mark(un)
                else:
                    pt = " ".join(re.sub(r"<[^>]+>", " ", un).split())
                    ref = pt or "[消息]"
            ref = ref[:100]
            return "〔引用|%s|%s〕%s" % (ref_user or "原消息", ref, title or "")
        if title and "[引用|" in title:
            return title + (desc or "")[:120]
        if "<appmsg" in body or mtype == "文件/链接/卡片":
            if title and desc:
                return "[链接] " + title + " — " + desc[:100]
            if title:
                return "[链接] " + title
            if desc:
                return "[链接] " + desc[:100]
        if title:
            return "[消息] " + title[:120]
        if desc:
            return "[消息] " + desc[:120]
        return "[消息]"

    body = (body.replace("\r", " ").replace("\n", " ")
            .replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
            .replace("&quot;", '"').replace("&#39;", "'"))
    if "<" in body and ">" in body:
        if "<emoji" in body:
            return _emoji_mark(body)
        if "<img" in body:
            return "[图片]"
        title = _xml_text(body, "title")
        plain = " ".join(re.sub(r"<[^>]+>", " ", body).split())
        if title:
            return "[消息] " + title[:120]
        if plain and not plain.lower().startswith("msg"):
            return "[消息] " + plain[:120]
        return "[消息]"
    return body[:600]


def content_signature(msgs):
    """对消息内容做稳定哈希，覆盖历史消息被编辑但条数/最新时间不变的情况。

    只取影响导出结果的字段：local_id、create_time、sender_username、type、content。
    用 JSON 编码避免字段值里的分隔符造成碰撞。
    """
    h = hashlib.blake2b(digest_size=16)
    for m in msgs:
        part = json.dumps([
            m.get("local_id"), m.get("create_time"), m.get("sender_username"),
            m.get("type"), m.get("content"),
        ], ensure_ascii=False, separators=(",", ":"), default=str)
        h.update(part.encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def refresh_keys(db):
    """强制从 Weixin.exe 内存重读密钥并校验，失败则保留现有缓存。"""
    try:
        found = db.extract_keys()
        if not found:
            return "无新密钥，沿用缓存"
        db._keys.update(found)
        ok = sum(1 for rel, _, _ in db._db_files if db._key_works(rel))
        if ok:
            db._save_keys()
        return f"重读密钥 {ok}/{len(db._db_files)} 可用"
    except Exception as e:
        return f"重读密钥失败，沿用缓存：{e}"


def export_once(progress=None, download_media=True, full=False, key_scan=True):
    """执行一次导出。progress(msg) 用于上报进度，返回统计字典。"""
    global DOWNLOAD_MEDIA
    DOWNLOAD_MEDIA = download_media

    def say(*parts):
        msg = " ".join(str(p) for p in parts)
        if progress:
            progress(msg)
        else:
            print(msg)

    say("数据源：", DB_DIR)
    db = WeChatDB(db_dir=DB_DIR)
    say("账号：", getattr(db, "account", "?"), "分片：", len(db._db_files))
    if key_scan:
        say(refresh_keys(db))
    else:
        say("跳过密钥重读，使用缓存")

    own_wxid = getattr(db, "wxid", "") or ""
    state = {} if full else load_state()
    used = {v["file"].lower() for v in state.values()}
    nicks, seen, md = {}, {}, None
    written = skipped = total_msgs = latest = media_fail = 0

    def nick(u):
        if u not in nicks:
            try:
                nicks[u] = db.get_nickname(u) or u
            except Exception:
                nicks[u] = u
        return nicks[u]

    for s in db.get_sessions(limit=500):
        username = s.get("username") or ""
        if not username or username in ("weixin", "newsapp"):
            continue
        try:
            msgs = db.get_messages(username, limit=100000) or []
        except Exception as e:
            say("跳过", username, e)
            continue
        if not msgs:
            continue
        msgs.sort(key=lambda m: m.get("create_time") or 0)
        last = float(msgs[-1].get("create_time") or 0)
        latest = max(latest, last)
        total_msgs += len(msgs)
        # 指纹：条数 + 最新时间 + 内容哈希（覆盖历史消息编辑）+ 媒体开关
        sig = {
            "count": len(msgs),
            "last": last,
            "hash": content_signature(msgs),
            "media": DOWNLOAD_MEDIA,
        }
        old = state.get(username, {})
        if old.get("sig") == sig and os.path.isfile(os.path.join(OUT_DIR, old["file"])):
            skipped += 1
            continue

        name = nick(username)
        fname = old.get("file")
        if not fname:
            base = safe_name(name, username)
            fname = base + ".md"
            if fname.lower() in used:  # 同名联系人不再互相覆盖
                fname = "%s_%s.md" % (base, safe_name(username, "id")[-8:])
            used.add(fname.lower())
        media = old.get("media", {})
        lines = ["# " + name, "", "- 账号/ID：`%s`" % username, "- 消息数：%d" % len(msgs),
                 "- 时间范围：[%s ~ [%s" % (fmt_time(msgs[0].get("create_time")), fmt_time(last)),
                 "", "---", ""]
        for m in msgs:
            t = m.get("create_time") or 0
            mtype = m.get("type") or ""
            uid = m.get("sender_username") or ""
            if mtype == "系统消息":
                sender, mark = "系统消息", ""
            else:
                sender = "我" if uid == own_wxid else (nick(uid) if uid else name)
                mark = MEDIA_MARK.get(mtype, "")
            line = "`[%s]` **%s**：%s%s" % (fmt_time(t), sender.replace("\n", " "), mark,
                                            fmt_content(m, own_wxid))
            sub = MEDIA_SUBDIR.get(mtype) if DOWNLOAD_MEDIA else None
            lid = m.get("local_id")
            if sub not in (None, "动画表情", "文件") and lid is not None:
                key = "%s_%s" % (lid, int(t))
                rel = media.get(key)
                if not rel or not os.path.isfile(os.path.join(OUT_DIR, rel)):
                    try:
                        if md is None:
                            from wechatauto.media import MediaDownloader
                            md = MediaDownloader(db)
                            try:
                                md.detect_image_key()
                            except Exception:
                                pass
                        rel = download(md, username, lid, os.path.join(MEDIA_DIR, sub), seen)
                    except Exception:
                        rel = None
                    if rel:
                        media[key] = rel
                    else:
                        media_fail += 1
                if rel:
                    line += " (%s)" % rel
            lines += [line, ""]

        write_atomic(os.path.join(OUT_DIR, fname), "\n".join(lines))
        state[username] = {"file": fname, "sig": sig, "media": media}
        save_state(state)  # 逐会话保存，中断后可续传
        written += 1

    say("未变化跳过：", skipped, " 媒体失败：", media_fail)
    say("导出会话：", written)
    say("导出消息：", total_msgs)
    say("最新消息：", fmt_time(latest) if latest else "-")
    say("输出目录：", OUT_DIR)
    return {"written": written, "skipped": skipped, "messages": total_msgs,
            "media_fail": media_fail, "latest": fmt_time(latest) if latest else "-",
            "out_dir": OUT_DIR, "db_dir": DB_DIR}


if __name__ == "__main__":
    export_once(key_scan="--no-key-scan" not in sys.argv)
