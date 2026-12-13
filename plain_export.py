# -*- coding: utf-8 -*-
"""明文聊天记录目录：把 Markdown 导出整理成 Notepad 可直接打开的 TXT。

目录结构：
    data/明文聊天记录/
        会话名/
            聊天记录.txt
            选中消息/
                20261206_143012_选中3条.txt
"""
import ctypes
import os
import re
import subprocess
import time

import config

ROOT = os.path.join(config.DATA_DIR, "明文聊天记录")
os.makedirs(ROOT, exist_ok=True)


def safe_name(name):
    name = re.sub(r'[\\/:*?"<>|]', "_", str(name or "未命名会话")).strip()
    return name[:80] or "未命名会话"


def session_dir(name):
    path = os.path.join(ROOT, safe_name(name))
    os.makedirs(path, exist_ok=True)
    return path


def _source_path(file):
    if not file:
        return ""
    return os.path.join(config.EXPORT_ROOT, os.path.basename(file))


def _write_txt(path, lines):
    with open(path, "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write("\n".join(str(x or "") for x in lines))


def _lines_from_md(src):
    with open(src, encoding="utf-8", errors="replace") as f:
        raw = f.read().splitlines()
    lines = []
    for ln in raw:
        if ln.strip() == "---":
            continue
        if ln.startswith("# ") or ln.startswith("- 账号/ID") or ln.startswith("- 消息数") or ln.startswith("- 时间范围"):
            continue
        if not ln.strip():
            continue
        lines.append(ln)
    return lines


def ensure_session(name, file=None):
    """确保会话目录存在，并在源文件更新时重建 TXT。"""
    folder = session_dir(name)
    txt = os.path.join(folder, "聊天记录.txt")
    src = _source_path(file)
    need = not os.path.isfile(txt)
    if not need and src and os.path.isfile(src):
        need = os.path.getmtime(src) > os.path.getmtime(txt)
    if need and src and os.path.isfile(src):
        _write_txt(txt, _lines_from_md(src))
    elif not os.path.isfile(txt):
        _write_txt(txt, ["会话：" + safe_name(name), "（暂无导出的明文聊天记录）"])
    return folder


def ensure_all():
    """为每个导出的会话生成 TXT 明文副本。"""
    os.makedirs(ROOT, exist_ok=True)
    for name in sorted(os.listdir(config.EXPORT_ROOT)):
        if not name.endswith(".md") or name.startswith("_"):
            continue
        ensure_session(name[:-3], name)
    return ROOT


def open_root():
    ensure_all()
    os.startfile(ROOT)


def session_file(name, file=None):
    """返回会话 TXT 路径。"""
    folder = ensure_session(name, file)
    return os.path.join(folder, "聊天记录.txt")


def open_session(name, file=None):
    folder = ensure_session(name, file)
    os.startfile(folder)
    return folder


def open_session_file(name, file=None):
    """直接打开当前会话的明文 TXT。"""
    path = session_file(name, file)
    os.startfile(path)
    return path


def locate_message_line(lines, item):
    """在已有 TXT 行里定位消息，返回 1-based 行号。"""
    day, tm, sender, body = (list(item) + [""] * 4)[:4]
    raw_ts = item[10] if len(item) > 10 else ""
    needle = f"[{raw_ts}" if raw_ts else f"[{day} {tm}"
    for i, line in enumerate(lines, 1):
        if needle in line and (not sender or f"**{sender}**" in line):
            return i
    probe = body.strip()[:12]
    if probe:
        for i, line in enumerate(lines, 1):
            if needle in line and probe in line:
                return i
    return 1


def _find_notepad_window(path):
    u = ctypes.windll.user32
    base = os.path.basename(path)
    found = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(hwnd, _):
        n = u.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value
            if base in title or "记事本" in title or "Notepad" in title:
                found.append(hwnd)
                return False
        return True

    u.EnumWindows(proto(cb), 0)
    return found[0] if found else 0


def _send_notepad_goto(line, path=""):
    """在已打开的记事本里发送 Ctrl+G + 行号 + Enter。"""
    try:
        u = ctypes.windll.user32
        hwnd = _find_notepad_window(path) or u.GetForegroundWindow()
        if not hwnd:
            return
        u.ShowWindow(hwnd, 9)
        u.SetForegroundWindow(hwnd)
        time.sleep(0.12)
        VK_CONTROL, KEY_G, VK_RETURN = 0x11, 0x47, 0x0D
        u.keybd_event(VK_CONTROL, 0, 0, 0)
        u.keybd_event(KEY_G, 0, 0, 0)
        u.keybd_event(KEY_G, 0, 2, 0)
        u.keybd_event(VK_CONTROL, 0, 2, 0)
        time.sleep(0.15)
        for ch in str(line):
            u.keybd_event(0x30 + int(ch), 0, 0, 0)
            u.keybd_event(0x30 + int(ch), 0, 2, 0)
        u.keybd_event(VK_RETURN, 0, 0, 0)
        u.keybd_event(VK_RETURN, 0, 2, 0)
    except Exception:
        pass


def open_messages(name, file, items):
    """打开已有会话 TXT，并定位到第一条选中消息；不新建任何文件。"""
    path = session_file(name, file)
    with open(path, encoding="utf-8-sig") as f:
        lines = f.read().splitlines()
    line = locate_message_line(lines, items[0] if items else None) if items else 1
    subprocess.Popen(["notepad.exe", path])
    time.sleep(0.8)
    _send_notepad_goto(line, path)
    return path, line
