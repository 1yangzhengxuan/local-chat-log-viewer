"""主程序入口：三栏布局、后台数据构建、导出/明文定位与多选交互。"""

import datetime
import queue
import os
import re
import sys
import threading
import time
import tkinter as tk

import theme  
from theme import P, font

_PROJECT = os.path.dirname(os.path.abspath(__file__))
if _PROJECT not in sys.path:
    sys.path.insert(0, _PROJECT)

import data_core as core
import app_log
from row_model import MessageRow
import plain_export
import animations as anim
import aa
from PIL import ImageTk

from chat_view import ChatView
from contact_list import ContactList
from image_viewer import open_image
from widgets import (Button, Card, IndeterminateBar, SearchBar, Segmented,
                     badge, dot, lbl)
from soft_scrollbar import SoftScrollbar

MAX_ROWS = 160
sys.setswitchinterval(0.002)   
LEFT_W = 304
RIGHT_W = 330


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("本地聊天记录查看器")
        self.configure(bg=theme.BG)

        screen_w = self.winfo_screenwidth() or P(1280)
        screen_h = self.winfo_screenheight() or P(800)
        ui_w = min(1640, max(1120, int((screen_w - P(48)) / theme.SCALE)))
        ui_h = min(1000, max(700, int((screen_h - P(48)) / theme.SCALE)))
        w = max(P(1120), min(P(ui_w), screen_w - P(48)))
        h = max(P(700), min(P(ui_h), screen_h - P(48)))
        self.geometry(f"{w}x{h}+{max(0, (screen_w - w) // 2)}+{max(0, (screen_h - h) // 2)}")
        self.minsize(P(1040), P(640))

        self._sessions = []
        self._sel_file = None
        self._cur_name = ""
        self._cur_items = []
        self._cur_rec = {}
        self._gen = 0
        self._search_job = None
        self._closed = False
        self._busy = False
        self._pulse = None
        self._head_photo = None
        self._ui_queue = queue.Queue()
        self._ui_deadline = []
        app_log.init()

        self._build()
        self.after(30, self._drain_ui)
        threading.Thread(target=lambda: core.avatar_for("预热"), daemon=True).start()
        if os.environ.get("WXDASH_PERF") or "--perf" in sys.argv:
            try:
                import perf
                perf.install(self)
            except ImportError:
                pass
        self.after(10, lambda: anim.fade_in(self, 260))
        self.after(120, self.full_refresh)
        self.after(600, self.ensure_recall)
        self.after(1500, self.refresh_recall)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build(self):
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=0, minsize=P(LEFT_W))
        self.grid_columnconfigure(1, weight=1)
        self.grid_columnconfigure(2, weight=0, minsize=P(RIGHT_W))
        self._build_left()
        self._build_center()
        self._build_right()

    def _build_left(self):
        left = Card(self, fill=theme.SURFACE, radius=28, outer=theme.BG, width=P(LEFT_W))
        left.grid(row=0, column=0, sticky="nsew", padx=(P(14), P(7)), pady=P(14))
        b = left.body
        b.grid_rowconfigure(2, weight=1)
        b.grid_columnconfigure(0, weight=1)

        brand = tk.Frame(b, bg=theme.SURFACE)
        brand.grid(row=0, column=0, sticky="ew", padx=P(14), pady=(P(14), P(10)))
        badge(brand, "微", 42, theme.ACCENT, "#FFFFFF", theme.SURFACE, 15, 18).pack(side="left")
        names = tk.Frame(brand, bg=theme.SURFACE)
        names.pack(side="left", padx=P(12))
        lbl(names, "聊天数据面板", 18, True, theme.TXT).pack(anchor="w")
        lbl(names, "本地缓存 · 只读浏览", 12, False, theme.MUTED).pack(anchor="w")

        self.search = SearchBar(b, "搜索会话", on_change=self._on_search, outer=theme.SURFACE)
        self.search.grid(row=1, column=0, sticky="ew", padx=P(14), pady=(0, P(8)))

        self.slist = ContactList(
            b, avatar_lookup=core.avatar_for,
            on_select=lambda name, file: self.open_session(file, name), bg=theme.SURFACE)
        self.slist.grid(row=2, column=0, sticky="nsew", padx=(P(6), P(2)))

        foot = tk.Frame(b, bg=theme.SURFACE)
        foot.grid(row=3, column=0, sticky="ew", padx=P(14), pady=(P(8), P(14)))
        foot.grid_columnconfigure(0, weight=1)
        foot.grid_columnconfigure(1, weight=1)
        self.progress = IndeterminateBar(foot, theme.SURFACE)
        self.progress.grid(row=0, column=0, sticky="ew", pady=(0, P(8)))
        self.status = lbl(foot, "准备中", 12, False, theme.MUTED, justify="left",
                          wraplength=P(LEFT_W - 70))
        self.status.grid(row=1, column=0, sticky="ew", pady=(0, P(10)))
        self.btn_refresh = Button(foot, "重新载入", self.full_refresh, kind="filled",
                                  height=40, outer=theme.SURFACE)
        self.btn_refresh.grid(row=2, column=0, sticky="ew", padx=(0, P(4)))
        self.btn_plain = Button(foot, "明文记录", self._open_plain_root, kind="tonal",
                                height=40, outer=theme.SURFACE)
        self.btn_plain.grid(row=2, column=1, sticky="ew", padx=(P(4), 0))

    def _build_center(self):
        center = Card(self, fill=theme.SURFACE, radius=28, outer=theme.BG)
        center.grid(row=0, column=1, sticky="nsew", padx=P(7), pady=P(14))
        b = center.body
        b.grid_rowconfigure(2, weight=1)
        b.grid_columnconfigure(0, weight=1)

        head = tk.Frame(b, bg=theme.SURFACE)
        head.grid(row=0, column=0, sticky="ew", padx=P(18), pady=(P(14), P(12)))
        head.grid_columnconfigure(1, weight=1)
        asz = P(44)
        self.head_avatar = tk.Canvas(head, width=asz, height=asz, bg=theme.SURFACE,
                                     highlightthickness=0, bd=0)
        self.head_avatar.grid(row=0, column=0, rowspan=2, padx=(0, P(14)))
        self.viewer_title = lbl(head, "未选择会话", 18, True, theme.TXT)
        self.viewer_title.grid(row=0, column=1, sticky="sw")
        self.viewer_sub = lbl(head, "", 12, False, theme.MUTED)
        self.viewer_sub.grid(row=1, column=1, sticky="nw")
        self.seg = Segmented(head, ["记录", "复原"], command=lambda v: self._start_view(
            self._cur_items, self._cur_rec), outer=theme.SURFACE, height=36, seg_w=68)
        self.seg.grid(row=0, column=2, rowspan=2, sticky="e")
        self.btn_plain_session = Button(head, "明文", self._open_plain_session,
                                       kind="tonal", height=32, width=P(64), size=12)
        self.btn_plain_session.grid(row=0, column=3, rowspan=2, sticky="e", padx=(P(8), 0))
        self.btn_export = Button(head, "导出", self._start_export,
                                 kind="filled", height=32, width=P(64), size=12)
        self.btn_export.grid(row=0, column=4, rowspan=2, sticky="e", padx=(P(8), 0))

        tk.Frame(b, height=1, bg=theme.OUTLINE).grid(row=1, column=0, sticky="ew", padx=P(18))

        self.chat = ChatView(b, avatar_lookup=core.avatar_for,
                             on_open_image=lambda p: open_image(self, p),
                             on_context_menu=self._show_chat_menu,
                             on_selection_change=self._update_multi_count,
                             multi_mode_changed=self._set_multi_bar,
                             bg=theme.SURFACE)
        self.chat.grid(row=2, column=0, sticky="nsew", padx=(P(6), P(2)), pady=(P(2), P(8)))

        self._build_multi_bar(b)

        self._context_index = None
        self.chat_menu = tk.Menu(self, tearoff=0, bg=theme.SURFACE, fg=theme.TXT,
                                 activebackground=theme.SELECTED,
                                 activeforeground=theme.ACCENT_DARK)
        self.chat_menu.add_command(label="多选", command=self._enter_multi_mode)
        self.chat_menu.add_command(label="打开此条消息所在明文位置",
                                   command=self._open_context_message)

        self.after(50, lambda: self.chat.set_empty(
            "选择一个会话", "从左侧列表点开联系人或群聊，阅读本地聊天记录"))

    def _tile(self, parent, row, col, caption, color, big=True):
        t = Card(parent, fill=theme.CONTAINER, radius=18, outer=theme.SURFACE, height=P(70))
        t.grid(row=row, column=col, sticky="ew", padx=P(4), pady=P(4))
        tb = t.body
        top = tk.Frame(tb, bg=theme.CONTAINER)
        top.pack(anchor="w", padx=P(10 if big else 6), pady=(P(8), 0))
        v = lbl(top, "—", 22 if big else 19, True, theme.TXT, bg=theme.CONTAINER)
        v.pack(side="left")
        cap = tk.Frame(tb, bg=theme.CONTAINER)
        cap.pack(anchor="w", padx=P(10 if big else 6), pady=(0, P(6)))
        if big:
            dot(cap, color, 7, theme.CONTAINER).pack(side="left", padx=(0, P(6)))
        lbl(cap, caption, 12 if big else 11, False, theme.MUTED, bg=theme.CONTAINER).pack(side="left")
        v._val = 0
        return v

    def _build_right(self):
        right = tk.Frame(self, bg=theme.BG, width=P(RIGHT_W))
        right.grid(row=0, column=2, sticky="nsew", padx=(P(7), P(14)), pady=P(14))
        right.grid_propagate(False)
        right.grid_rowconfigure(1, weight=1)
        right.grid_columnconfigure(0, weight=1)

        ov = Card(right, fill=theme.SURFACE, radius=28, outer=theme.BG)
        ov.grid(row=0, column=0, sticky="ew")
        ob = ov.body
        ob.grid_columnconfigure((0, 1), weight=1, uniform="m")
        lbl(ob, "数据概览", 16, True, theme.TXT).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=P(14), pady=(P(14), 0))
        lbl(ob, "本地缓存快照", 12, False, theme.MUTED).grid(
            row=1, column=0, columnspan=2, sticky="w", padx=P(14), pady=(0, P(6)))
        pad = tk.Frame(ob, bg=theme.SURFACE)
        pad.grid(row=2, column=0, columnspan=2, sticky="ew", padx=P(10))
        pad.grid_columnconfigure((0, 1), weight=1, uniform="t")
        self.metric_vars = [
            self._tile(pad, 0, 0, "消息总数", theme.ACCENT),
            self._tile(pad, 0, 1, "会话数", "#2BA5B8"),
            self._tile(pad, 1, 0, "图片 / 视频", "#F2A33A"),
            self._tile(pad, 1, 1, "语音 / 通话", "#8B6CEF"),
        ]
        latest = Card(ob, fill=theme.CONTAINER, radius=18, outer=theme.SURFACE, height=P(42))
        latest.grid(row=3, column=0, columnspan=2, sticky="ew", padx=P(14), pady=(P(6), P(14)))
        lb = latest.body
        lbl(lb, "最新消息", 12, False, theme.MUTED, bg=theme.CONTAINER).pack(side="left", padx=(P(8), 0))
        self.latest_var = lbl(lb, "—", 13, True, theme.TXT, bg=theme.CONTAINER, anchor="e")
        self.latest_var.pack(side="right", padx=P(8))
        self.after(30, ov.fit_height)

        rec = Card(right, fill=theme.SURFACE, radius=28, outer=theme.BG)
        rec.grid(row=1, column=0, sticky="nsew", pady=(P(14), 0))
        rb = rec.body
        rb.grid_rowconfigure(2, weight=1)
        rb.grid_columnconfigure(0, weight=1)
        rh = tk.Frame(rb, bg=theme.SURFACE)
        rh.grid(row=0, column=0, sticky="ew", padx=P(14), pady=(P(14), P(8)))
        lbl(rh, "撤回复原（只读）", 16, True, theme.TXT).pack(side="left")
        self.rec_status = lbl(rh, "检测中", 12, False, theme.MUTED)
        self.rec_status.pack(side="right")
        self._dot_photos = {}
        self.rec_dot = tk.Label(rh, bd=0, highlightthickness=0, bg=theme.SURFACE)
        self.rec_dot.pack(side="right", padx=(0, P(6)))
        self._set_dot(theme.MUTED)

        strip = tk.Frame(rb, bg=theme.SURFACE)
        strip.grid(row=1, column=0, sticky="ew", padx=P(10), pady=(0, P(6)))
        strip.grid_columnconfigure((0, 1, 2), weight=1, uniform="r")
        self.rec_vars = []
        for i, (key, color) in enumerate((("已镜像", theme.ACCENT), ("覆盖会话", "#2BA5B8"),
                                          ("撤回事件", theme.ERR))):
            self.rec_vars.append(self._tile(strip, 0, i, key, color, big=False))

        box = Card(rb, fill=theme.CONTAINER, radius=20, outer=theme.SURFACE)
        box.grid(row=2, column=0, sticky="nsew", padx=P(14), pady=(0, P(14)))
        bb = box.body
        bb.grid_rowconfigure(0, weight=1)
        bb.grid_columnconfigure(0, weight=1)
        self.rec_text = tk.Text(bb, font=font(13), bg=theme.CONTAINER, fg=theme.TXT, bd=0,
                                relief="flat", highlightthickness=0, wrap="word",
                                padx=P(6), pady=P(4), spacing1=P(2), spacing3=P(2),
                                cursor="arrow", insertwidth=0)
        self.rec_text.grid(row=0, column=0, sticky="nsew", padx=(P(8), 0), pady=P(6))
        sb = SoftScrollbar(bb, command=self.rec_text.yview, width=P(10), bg=theme.CONTAINER,
                           thumb=theme.THUMB, thumb_hover=theme.THUMB_H)
        sb.grid(row=0, column=1, sticky="ns", padx=(0, P(2)), pady=P(6))
        self.rec_text.configure(yscrollcommand=sb.set)
        self.rec_text.tag_configure("h", font=font(13, True), foreground=theme.ACCENT_DARK,
                                    spacing1=P(8))
        self.rec_text.tag_configure("herr", font=font(13, True), foreground=theme.ERR,
                                    spacing1=P(8))
        self.rec_text.tag_configure("who", font=font(13, True), foreground=theme.TXT)
        self.rec_text.tag_configure("time", font=font(12), foreground=theme.MUTED)
        self.rec_text.tag_configure("msg", font=font(13), foreground=theme.TXT2, lmargin1=P(10),
                                    lmargin2=P(10))
        self._rec_write([("等待防撤回镜像…", "time")])

    def _set_dot(self, color):
        ph = self._dot_photos.get(color)
        if ph is None:
            ph = self._dot_photos[color] = ImageTk.PhotoImage(aa.circle(P(8), color))
        self.rec_dot.configure(image=ph)

    def _ui(self, fn, delay=0):
        if threading.current_thread() is threading.main_thread():
            self.after(delay, fn)
        else:
            self._ui_queue.put((time.monotonic() + delay / 1000.0, fn))

    def _drain_ui(self):
        if self._closed:
            return
        now = time.monotonic()
        pending = []
        while True:
            try:
                deadline, fn = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            if deadline <= now:
                try:
                    fn()
                except Exception:
                    app_log.log.exception("UI 回调异常")
            else:
                pending.append((deadline, fn))
        for item in pending:
            self._ui_queue.put(item)
        self.after(30, self._drain_ui)

    def _set_status(self, text, kind="muted"):
        color = {"ok": theme.OK, "err": theme.ERR, "busy": theme.ACCENT,
                 "warn": theme.WARN}.get(kind, theme.MUTED)
        self.status.configure(text=text, fg=color)

    def _set_num(self, label, val):
        old = getattr(label, "_val", 0)
        label._val = val
        if old == val:
            label.configure(text=f"{val:,}")
            return
        anim.count_up(label, lambda v: label.configure(text=f"{v:,}"), val, start=old)

    def _rec_write(self, parts):
        self.rec_text.configure(state="normal")
        self.rec_text.delete("1.0", "end")
        for text, tag in parts:
            self.rec_text.insert("end", text, tag)
        self.rec_text.configure(state="disabled")

    def _set_header_avatar(self, name):
        cv = self.head_avatar
        cv.delete("all")
        size = P(44)
        path = core.avatar_for(name)
        img = aa.avatar_img(path, size) if (path and os.path.isfile(path)) else None
        if img is not None:
            self._head_photo = ImageTk.PhotoImage(img)
            cv.create_image(0, 0, image=self._head_photo, anchor="nw")
        else:
            self._head_photo = ImageTk.PhotoImage(aa.circle(size, theme.avatar_color(name)))
            cv.create_image(0, 0, image=self._head_photo, anchor="nw")
            cv.create_text(size // 2, size // 2, text=(name or "?")[:1].upper(),
                           font=font(18, True), fill="#FFFFFF")

    def _open_plain_root(self):
        try:
            plain_export.open_root()
        except Exception as e:
            self._set_status(f"打开明文目录失败：{e}", "err")

    def _open_plain_session(self):
        if not self._sel_file:
            self._set_status("请先选择一个会话", "warn")
            return
        try:
            path = plain_export.open_session_file(self._cur_name, self._sel_file)
            self._set_status(f"已打开当前会话明文文件：{os.path.basename(path)}", "ok")
        except Exception as e:
            self._set_status(f"打开会话明文文件失败：{e}", "err")

    def _start_export(self):
        if self._busy or self._closed:
            return
        self._busy = True
        self.btn_export.set_disabled(True)
        self.btn_export.set_text("导出中…")
        self.progress.start()
        self._set_status("开始导出，请确保聊天软件已登录…", "busy")

        def report(msg):
            if not self._closed:
                self._ui(0, lambda m=str(msg): self._set_status(m[:120], "busy"))

        def work():
            try:
                import exporter
                result = exporter.export_once(progress=report)
                if not self._closed:
                    self._ui(0, lambda: self._set_status(
                        f"导出完成：{result['written']} 个会话 / {result['messages']} 条消息", "ok"))
                    self._ui(100, self.full_refresh)
            except Exception as e:
                if not self._closed:
                    self._ui(0, lambda m=str(e): self._set_status(f"导出失败：{m[:120]}", "err"))
            finally:
                if not self._closed:
                    self._ui(0, self._export_done)

        threading.Thread(target=work, daemon=True).start()

    def _export_done(self):
        self._busy = False
        self.progress.stop()
        self.btn_export.set_disabled(False)
        self.btn_export.set_text("导出")

    def _build_multi_bar(self, parent):
        bar = tk.Frame(parent, bg=theme.SURFACE, height=P(44),
                       highlightthickness=1, highlightbackground=theme.OUTLINE)
        self.multi_bar = bar
        self.multi_count = lbl(bar, "已选 0 条", 11, False, theme.MUTED,
                               bg=theme.SURFACE)
        self.multi_count.pack(side="left", padx=P(14))
        btn_plain = Button(
            bar, "打开明文记录", self._open_selected_messages,
            kind="filled", width=P(96), height=28, size=11,
            outer=theme.SURFACE)
        btn_plain.pack(side="right", padx=P(6), pady=P(6))
        btn_all = Button(
            bar, "全选", self.chat.select_all,
            kind="tonal", width=P(68), height=28, size=11,
            outer=theme.SURFACE)
        btn_all.pack(side="right", padx=P(6), pady=P(6))
        bar.place_forget()

    def _set_multi_bar(self, show):
        if show:
            self.multi_bar.place(relx=0, rely=1, relwidth=1, anchor="sw")
            self._update_multi_count(len(self.chat.selected))
        else:
            self.multi_bar.place_forget()

    def _update_multi_count(self, count):
        try:
            self.multi_count.configure(text=f"已选 {count} 条")
        except Exception as _e:
            app_log.log.warning('dashboard_gui.py: 忽略异常 %s', _e)
    def _show_chat_menu(self, x, y, idx=None):
        self._context_index = idx
        self.chat_menu.tk_popup(x, y)

    def _enter_multi_mode(self):
        if self._context_index is None:
            return
        self.chat.enter_multi_mode(self._context_index)
        self._set_status("多选模式：点击消息选中，再次点击取消", "info")

    def _open_context_message(self):
        item = self.chat.context_item()
        if not item:
            return
        try:
            path, line, located = plain_export.open_messages(
                self._cur_name, self._sel_file, [item], parent=self)
            msg = (f"已在 {os.path.basename(path)} 定位到第 {line} 行" if located
                   else f"已打开 {os.path.basename(path)}，未找到该消息位置")
            self._set_status(msg, "ok" if located else "warn")
        except Exception as e:
            self._set_status(f"打开明文文件失败：{e}", "err")

    def _open_selected_messages(self):
        items = self.chat.selected_items()
        if not items:
            self._set_status("请先点击消息进行选择", "warn")
            return
        try:
            path, line, located = plain_export.open_messages(
                self._cur_name, self._sel_file, items, parent=self)
            msg = (f"已在 {os.path.basename(path)} 定位到第 {line} 行（{len(items)} 条选中）"
                   if located else f"已打开 {os.path.basename(path)}，未找到该消息位置")
            self._set_status(msg, "ok" if located else "warn")
        except Exception as e:
            self._set_status(f"打开明文文件失败：{e}", "err")

    def full_refresh(self):
        if self._busy or self._closed:
            return
        self._busy = True
        self.btn_refresh.set_disabled(True)
        self.btn_refresh.set_text("载入中…")
        self.progress.start()
        self._set_status("正在读取本地缓存…", "busy")

        def work():
            try:
                d = core.build_data()
                try:
                    plain_export.ensure_all()
                except Exception:
                    app_log.log.exception("生成明文目录失败")
                if not self._closed:
                    self._ui(0, lambda: self._apply_data(d))
            except Exception as e:
                msg = str(e)
                if not self._closed:
                    self._ui(0, lambda: self._set_status(f"读取失败：{msg}", "err"))
            finally:
                if not self._closed:
                    self._ui(500, self._refresh_done)

        threading.Thread(target=work, daemon=True).start()

    def _refresh_done(self):
        self._busy = False
        self.progress.stop()
        self.btn_refresh.set_disabled(False)
        self.btn_refresh.set_text("重新载入")

    def _apply_data(self, d):
        if self._closed:
            return
        self._sessions = [(s["name"], s["file"], s["count"]) for s in d["sessions"]]
        self._render_sessions(self.search.get())
        o = d["overview"]
        types = d.get("types", {})
        media = sum(types.get(k, 0) for k in ("图片", "视频", "表情"))
        voice = sum(types.get(k, 0) for k in ("语音", "通话"))
        for v, val in zip(self.metric_vars, (o["messages"], o["sessions"], media, voice)):
            self._set_num(v, val)
        latest = d.get("latest_message") or ""
        self.latest_var.configure(text=latest[:16] or "—")
        try:
            age = (datetime.date.today() - datetime.date.fromisoformat(latest[:10])).days
            age_text = f"数据截止 {latest[:10]}（{age} 天前）· 本地缓存"
            kind = "ok" if age <= 3 else "warn"
        except Exception:
            age_text, kind = "数据截止时间未知", "warn"
        self._set_status(age_text, kind)

    def _on_search(self, _e=None):
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(160, lambda: self._render_sessions(self.search.get()))

    def _render_sessions(self, q=""):
        q = (q or "").strip().lower()
        rows = [(name, cnt, file) for name, file, cnt in self._sessions
                if not q or q in name.lower()]
        sel_name = next((n for n, f, _ in self._sessions if f == self._sel_file), None)
        self.slist.set_rows(rows[:MAX_ROWS], selected=sel_name)

    def open_session(self, file, name):
        self._sel_file = file
        self._cur_name = name
        self.slist.set_selected(name)
        self._set_header_avatar(name)
        self.viewer_title.configure(text=name[:10] + ("…" if len(name) > 10 else ""))
        self.viewer_sub.configure(text="读取中…")
        self.chat.set_empty("正在读取会话", "", loading=True)
        gen = self._gen = self._gen + 1
        t0 = time.monotonic()
        mode = self.seg.get()  

        def later(fn):
            wait = max(0, int(350 - (time.monotonic() - t0) * 1000))
            self._ui(lambda: gen == self._gen and not self._closed and fn(), wait)

        def work():
            try:
                items = core.parse_session(core.read_session(file))
                drops = core.LAST_PARSE_DROPS
                rec = core.session_recalls(file)
                self._cur_items, self._cur_rec = items, rec
                rows, sub, empty = self._build_rows(items, rec, mode)
                if drops:
                    sub = f"{sub} · 丢弃 {drops} 行无法解析"
                self.chat.prefetch(rows)
                if not self._closed and gen == self._gen:
                    later(lambda: self._present(rows, sub, empty))
            except Exception as e:
                msg = str(e)
                if not self._closed and gen == self._gen:
                    later(lambda: self.chat.set_empty("读取失败", msg))

        threading.Thread(target=work, daemon=True).start()

    def _start_view(self, items, rec):
        if self._closed:
            return
        gen = self._gen = self._gen + 1
        mode = self.seg.get()

        def work():
            rows, sub, empty = self._build_rows(items, rec, mode)
            self.chat.prefetch(rows)
            if not self._closed and gen == self._gen:
                self._ui(0, lambda: self._present(rows, sub, empty))

        threading.Thread(target=work, daemon=True).start()

    def _present(self, rows, sub, empty):
        if self._closed:
            return
        self.viewer_sub.configure(text=sub)
        if empty:
            self.chat.set_empty(*empty)
        else:
            self.chat.set_items(rows)

    def _build_rows(self, items, rec, mode="记录"):
        """在后台线程把原始消息构建为 MessageRow 列表。

        items: parse_session 的 [(时间戳, 发送者, 正文, 媒体), ...]
        rec:   recall_snapshot 的结果字典
        mode:  "记录" 或 "复原"，由主线程读取 seg 后传入
        返回 (rows: list[MessageRow], sub: 副标题, empty: 空状态元组或 None)
        """
        rows = []
        if mode == "复原":
            got = rec.get("items") or []
            seen, recalls = set(), []
            for x in got:
                sender = x.get("sender") or x.get("revoker") or ""
                key = (x.get("t"), sender, core.brief(x.get("text")))
                if key not in seen:
                    x["sender"] = sender
                    seen.add(key)
                    recalls.append(x)
            sub = f"撤回复原 · 共 {len(recalls)} 条"
            if not recalls:
                return rows, sub, ("该会话没有已复原的撤回消息",
                                   "只有监听运行期间被撤回并镜像的消息才会出现在这里")
            for x in recalls[:300]:
                t = core.fmt_time(x["t"])
                raw_sender = x.get("sender") or x.get("revoker") or ""
                if raw_sender.startswith("wxid_"):
                    sender = core.sender_name(raw_sender)
                elif raw_sender:
                    sender = core.chat_name(raw_sender)
                else:
                    sender = "未知"
                rows.append(MessageRow(
                    show_day=t[:10], show_time=f"{sender} {t[11:16]}", sender=sender,
                    text=core.brief(x.get("text"), 200), mine=False, media="",
                    is_recall=True, kind="recall", qwho="", qorig="", ts=t))
            return rows, sub, None

        if not items:
            return rows, "0 条消息", ("该会话没有消息", "")
        shown = items[-600:]
        sub = f"共 {len(items):,} 条 · 最近 {len(shown):,} 条"
        last_day = last_min = ""
        for entry in shown:
            ts, snd, body = entry[0], entry[1], entry[2]
            media = core.media_path(entry[3]) if len(entry) > 3 and entry[3] else ""
            day = ts[:10] if ts else ""
            show_day = day if day and day != last_day else ""
            if day:
                last_day = day
            show_time = ""
            if ts and ts[:16] != last_min:
                show_time = ts[11:16]
                last_min = ts[:16]
            mine = snd == "我"
            is_system = snd == "系统消息"
            clean = re.sub(r"^[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]+\s*", "", body).strip()
            qwho, qorig, qbody = core.split_quote(clean)
            is_quote = "引用|" in clean
            em = re.fullmatch(r"\[表情\|([0-9a-fA-F]{32})\]", clean)
            is_emoji = bool(em) or clean == "[动画表情]"
            if em and not media:
                media = core.emoji_media_path(em.group(1))
            kind = ("system" if is_system else
                    "emoji" if is_emoji and not is_quote else
                    "quote" if is_quote else "normal")
            text = core.brief(qbody if is_quote else clean, 300)
            if is_emoji or (media and text.strip() in (
                    "[图片]", "[视频]", "[语音]", "[动画表情]",
                    "图片", "视频", "语音", "动画表情")):
                text = ""
            rows.append(MessageRow(
                show_day=show_day, show_time=show_time,
                sender="" if (mine or is_system) else snd,
                text=text, mine=mine, media=media, is_recall=False,
                kind=kind, qwho=qwho, qorig=qorig, ts=ts))
        return rows, sub, None

    def ensure_recall(self):
        def work():
            s = core.recall_snapshot()
            if s.get("ok"):
                for x in list(s["recent"]) + list(s["revocations"]):
                    x["name"] = core.chat_name(x["chat"])
            if not self._closed:
                self._ui(0, lambda: self._apply_recall(None, s))

        threading.Thread(target=work, daemon=True).start()

    def refresh_recall(self):
        if self._closed:
            return

        def work():
            s = core.recall_snapshot()
            if s.get("ok"):
                for x in list(s["recent"]) + list(s["revocations"]):
                    x["name"] = core.chat_name(x["chat"])      
            if not self._closed:
                self._ui(0, lambda: self._apply_recall(None, s))

        threading.Thread(target=work, daemon=True).start()

    def _stop_pulse(self):
        if self._pulse is not None:
            self._pulse.stop()
            self._pulse = None

    def _recall_who(self, x):
        raw = x.get("sender") or x.get("revoker") or ""
        if raw.startswith("wxid_"):
            return core.sender_name(raw)
        if raw:
            return core.chat_name(raw)
        return x.get("name") or x.get("chat") or "未知会话"

    def _apply_recall(self, start, r):
        if self._closed:
            return
        if not r.get("ok"):
            self._stop_pulse()
            self.rec_status.configure(text="无历史镜像库", fg=theme.MUTED)
            self._set_dot(theme.MUTED)
            return
        self._stop_pulse()
        self.rec_status.configure(text="只读查看历史镜像", fg=theme.MUTED)
        self._set_dot(theme.MUTED)
        for v, val in zip(self.rec_vars, (r["mirror"], r["sessions"], r["revoked"])):
            self._set_num(v, val)
        parts = []
        if r["revocations"]:
            parts.append(("最近撤回\n", "herr"))
            for x in r["revocations"]:
                parts.append((self._recall_who(x), "who"))
                parts.append((f"   {core.fmt_time(x['t'])[5:16]}\n", "time"))
                parts.append((f"{core.brief(x['text'], 60)}\n", "msg"))
        parts.append(("最新镜像\n", "h"))
        for x in r["recent"]:
            parts.append((self._recall_who(x), "who"))
            parts.append((f"   {core.fmt_time(x['t'])[5:16]}\n", "time"))
            parts.append((f"{core.brief(x['text'], 60)}\n", "msg"))
        yview = self.rec_text.yview()[0]
        self._rec_write(parts)
        self.rec_text.yview_moveto(yview)

    def _on_close(self):
        self._closed = True
        self._stop_pulse()
        self.chat.destroy()
        self.destroy()


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
