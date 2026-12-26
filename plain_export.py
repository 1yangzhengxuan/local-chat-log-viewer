"""明文聊天记录：生成 TXT、在记事本中定位消息行与唯一目录名。"""

import ctypes
import os
import re
import subprocess
import time

import config
from row_model import as_row

ROOT = os.path.join(config.DATA_DIR, "明文聊天记录")
os.makedirs(ROOT, exist_ok=True)


def safe_name(name):
    name = re.sub(r'[\\/:*?"<>|]', "_", str(name or "未命名会话")).strip()
    return name[:80] or "未命名会话"


def session_dir(name, file=None):
    base = safe_name(name)
    if file:
        stem = safe_name(os.path.splitext(os.path.basename(file))[0])
        if stem != base:
            base = "%s__%s" % (base, stem[:40])
    path = os.path.join(ROOT, base)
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
    folder = session_dir(name, file)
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
    folder = ensure_session(name, file)
    return os.path.join(folder, "聊天记录.txt")


def open_session(name, file=None):
    folder = ensure_session(name, file)
    os.startfile(folder)
    return folder


def open_session_file(name, file=None):
    path = session_file(name, file)
    os.startfile(path)
    return path


def locate_message_line(lines, item):
    """在明文 TXT 行列表中定位 item 对应消息的行号（1 起）。

    item 为 MessageRow 或旧 11 元组；用 ts 与发送者双重匹配，失败回退正文前缀。
    """
    r = as_row(item)
    day, tm, sender, body = r.show_day, r.show_time, r.sender, r.text
    raw_ts = r.ts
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


def _process_name(pid):
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(260)
        k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(ctypes.c_ulong(260)))
        return os.path.basename(buf.value).lower()
    finally:
        k.CloseHandle(h)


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
                pid = ctypes.c_ulong()
                u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if _process_name(pid.value) == "notepad.exe":
                    found.append(hwnd)
                    return False
        return True

    u.EnumWindows(proto(cb), 0)
    return found[0] if found else 0


def _send_notepad_goto(line, path=""):
    u = ctypes.windll.user32
    hwnd = _find_notepad_window(path)
    if not hwnd:
        return False
    u.ShowWindow(hwnd, 9)
    u.SetForegroundWindow(hwnd)
    time.sleep(0.12)
    if u.GetForegroundWindow() != hwnd:
        return False
    VK_CONTROL, KEY_G, VK_RETURN = 0x11, 0x47, 0x0D
    u.keybd_event(VK_CONTROL, 0, 0, 0)
    u.keybd_event(KEY_G, 0, 0, 0)
    u.keybd_event(KEY_G, 0, 2, 0)
    u.keybd_event(VK_CONTROL, 0, 2, 0)
    time.sleep(0.15)
    for ch in str(line):
        vk = 0x30 + int(ch)
        u.keybd_event(vk, 0, 0, 0)
        u.keybd_event(vk, 0, 2, 0)
    u.keybd_event(VK_RETURN, 0, 0, 0)
    u.keybd_event(VK_RETURN, 0, 2, 0)
    return True


def open_messages(name, file, items):
    path = session_file(name, file)
    with open(path, encoding="utf-8-sig") as f:
        lines = f.read().splitlines()
    line = locate_message_line(lines, items[0] if items else None) if items else 1
    subprocess.Popen(["notepad.exe", path])
    time.sleep(0.8)
    located = False
    try:
        located = _send_notepad_goto(line, path)
    except Exception:
        located = False
    return path, line, located
