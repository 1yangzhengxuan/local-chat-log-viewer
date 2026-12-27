"""明文聊天记录：生成 TXT、在内置只读窗口定位消息行与唯一目录名。"""

import os
import re
import tkinter as tk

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
    return 0


def open_plain_window(parent, path, line):
    """在内置只读 Toplevel 窗口显示明文并高亮定位到第 line 行（line<=0 不定位）。"""
    import theme
    win = tk.Toplevel(parent)
    win.title(os.path.basename(path))
    win.geometry("760x560")
    win.configure(bg=theme.SURFACE)

    bar = tk.Frame(win, bg=theme.SURFACE)
    bar.pack(fill="x", padx=10, pady=(10, 4))
    tk.Label(bar, text=f"明文记录 · 第 {line} 行" if line > 0 else "明文记录",
             bg=theme.SURFACE, fg=theme.MUTED, font=theme.font(11)).pack(side="left")
    tk.Button(bar, text="关闭", command=win.destroy, bg=theme.CONTAINER,
              fg=theme.TXT, relief="flat", padx=12, pady=4).pack(side="right")

    with open(path, encoding="utf-8-sig") as f:
        content = f.read()
    text = tk.Text(win, wrap="none", bg=theme.SURFACE, fg=theme.TXT,
                   relief="flat", font=theme.font(12), padx=10, pady=8)
    text.pack(fill="both", expand=True, padx=10, pady=(0, 10))
    text.tag_configure("locate", background=theme.SELECTED, foreground=theme.ACCENT_DARK)

    # 分批插入，避免几十万行一次性 insert 卡住主线程
    chunk = 200000
    def insert_batch(pos=0):
        if not win.winfo_exists():
            return
        part = content[pos:pos + chunk]
        if part:
            text.insert("end", part)
            win.after(1, lambda: insert_batch(pos + chunk))
            return
        text.configure(state="disabled")
        if line > 0:
            try:
                idx = f"{line}.0"
                text.tag_add("locate", idx, f"{line}.end")
                text.see(idx)
            except tk.TclError:
                pass
    insert_batch()
    return win


def open_messages(name, file, items, parent=None):
    """打开明文记录并定位首条选中消息；返回 (路径, 行号, 是否已定位)。"""
    path = session_file(name, file)
    with open(path, encoding="utf-8-sig") as f:
        lines = f.read().splitlines()
    if items:
        line = locate_message_line(lines, items[0])
    else:
        line = 1 if parent is not None else 0
    if parent is not None:
        open_plain_window(parent, path, line)
    return path, line, parent is not None and line > 0
