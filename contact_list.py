# -*- coding: utf-8 -*-
"""虚拟化会话列表：Canvas 自绘，抗锯齿圆角，悬停/选中颜色平滑过渡，惯性滚动。"""
import time
import tkinter as tk
import tkinter.font as tkfont

from PIL import ImageTk

import aa
import animations as anim
import theme
from soft_scrollbar import SoftScrollbar
from theme import P, font, mix

ROW_H = 62
AVATAR = 42


class ContactList(tk.Frame):
    HOVER_MS = 140
    SEL_MS = 240

    def __init__(self, master, avatar_lookup=None, on_select=None, bg=theme.SURFACE):
        super().__init__(master, bg=bg)
        self.bg = bg
        self.avatar_lookup = avatar_lookup
        self.on_select = on_select
        self.rows = []
        self.selected = None
        self.hover = None
        self._hover_t = {}
        self._sel_t = {}
        self._keep = {}
        self._avatars = {}
        self._drawn = set()
        self._timer = None
        self._last = 0.0
        self.row_h = P(ROW_H)
        self.f_name = tkfont.Font(family=theme.F, size=-P(15))
        self.f_sub = tkfont.Font(family=theme.F, size=-P(12))

        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vbar = SoftScrollbar(self, command=self._on_scroll, width=P(10), bg=bg,
                                  thumb=theme.THUMB, thumb_hover=theme.THUMB_H)
        self.vbar.pack(side="right", fill="y", padx=(0, P(2)))
        self.canvas.configure(yscrollcommand=self.vbar.set)
        self.scroller = anim.SmoothScroll(self.canvas, lambda: len(self.rows) * self.row_h,
                                          self._redraw)

        self.canvas.bind("<Configure>", lambda e: self._redraw(force=True))
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", self._on_wheel)
        self.canvas.bind("<Button-5>", self._on_wheel)
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", lambda e: self._set_hover(None))

    # ---------- 事件 ----------
    def _on_wheel(self, event):
        if event.num == 4:
            dy = -P(70)
        elif event.num == 5:
            dy = P(70)
        else:
            dy = -event.delta / 120.0 * P(70)
        self.scroller.wheel(dy)
        return "break"

    def _on_scroll(self, *args):
        self.scroller.cancel()
        self.canvas.yview(*args)
        self._redraw()

    def _idx_at(self, event):
        idx = int(self.canvas.canvasy(event.y) // self.row_h)
        return idx if 0 <= idx < len(self.rows) else None

    def _on_click(self, event):
        idx = self._idx_at(event)
        if idx is not None and self.on_select:
            row = self.rows[idx]
            self.on_select(row[0], row[2] if len(row) > 2 else row[0])

    def _on_motion(self, event):
        self._set_hover(self._idx_at(event))

    def _set_hover(self, idx):
        if idx == self.hover:
            return
        self.hover = idx
        self.canvas.configure(cursor="hand2" if idx is not None else "")
        if idx is not None:
            self._hover_t.setdefault(idx, 0.0)
        self._ensure_timer()

    # ---------- 数据 ----------
    def set_rows(self, rows, selected=None):
        self.rows = rows
        self.selected = selected
        self.hover = None
        self._hover_t = {}
        self._sel_t = {selected: 1.0} if selected else {}
        self.canvas.delete("all")
        self._drawn.clear()
        self._keep.clear()
        self._redraw(force=True)

    def set_selected(self, name):
        if self.selected == name:
            return
        self.selected = name
        if name:
            self._sel_t.setdefault(name, 0.0)
        self._ensure_timer()

    # ---------- 动画 ----------
    def _ensure_timer(self):
        if self._timer is None:
            self._last = time.perf_counter()
            self._timer = self.after(anim.FRAME_MS, self._tick)

    def _tick(self):
        self._timer = None
        now = time.perf_counter()
        dt = min(0.05, now - self._last)
        self._last = now
        dirty = set()
        name_idx = {r[0]: i for i, r in enumerate(self.rows)}
        for idx in list(self._hover_t):
            goal = 1.0 if idx == self.hover else 0.0
            cur = self._hover_t[idx]
            step = dt * 1000.0 / self.HOVER_MS
            nxt = min(goal, cur + step) if goal > cur else max(goal, cur - step)
            if nxt != cur:
                dirty.add(idx)
            if nxt == 0.0 and goal == 0.0:
                del self._hover_t[idx]
            else:
                self._hover_t[idx] = nxt
        for name in list(self._sel_t):
            goal = 1.0 if name == self.selected else 0.0
            cur = self._sel_t[name]
            step = dt * 1000.0 / self.SEL_MS
            nxt = min(goal, cur + step) if goal > cur else max(goal, cur - step)
            if nxt != cur and name in name_idx:
                dirty.add(name_idx[name])
            if nxt == 0.0 and goal == 0.0:
                del self._sel_t[name]
            else:
                self._sel_t[name] = nxt
        for i in dirty:
            if i in self._drawn:
                self._draw_row(i)
        busy = any(self._hover_t.get(i, 0) != (1.0 if i == self.hover else 0.0)
                   for i in self._hover_t) or any(
            self._sel_t[n] != (1.0 if n == self.selected else 0.0) for n in self._sel_t)
        if busy:
            self._timer = self.after(anim.FRAME_MS, self._tick)

    # ---------- 绘制 ----------
    def _redraw(self, force=False):
        cw = self.canvas.winfo_width() or P(300)
        top = self.canvas.canvasy(0)
        bottom = top + (self.canvas.winfo_height() or P(600))
        rh = self.row_h
        need = {i for i in range(len(self.rows))
                if i * rh <= bottom + P(60) and (i + 1) * rh >= top - P(60)}
        for i in self._drawn - need:
            self.canvas.delete("row%d" % i)
            self._keep.pop(i, None)
        for i in need:
            if force or i not in self._drawn:
                self._draw_row(i)
        self._drawn = set(need)
        self.canvas.configure(scrollregion=(0, 0, cw, max(len(self.rows) * rh, 1)))

    def _avatar_photo(self, name):
        path = self.avatar_lookup(name) if (self.avatar_lookup and name) else None
        if not path:
            return None
        if path in self._avatars:
            return self._avatars[path]
        img = aa.avatar_img(path, P(AVATAR))
        photo = ImageTk.PhotoImage(img) if img else None
        self._avatars[path] = photo
        return photo

    def _fit(self, text, font_obj, max_w):
        if font_obj.measure(text) <= max_w:
            return text
        while text and font_obj.measure(text + "…") > max_w:
            text = text[:-1]
        return text + "…"

    def _draw_row(self, i):
        if i >= len(self.rows):
            return
        cv = self.canvas
        tag = "row%d" % i
        cv.delete(tag)
        name, count = self.rows[i][0], self.rows[i][1]
        rh = self.row_h
        cw = cv.winfo_width() or P(300)
        y = i * rh
        keep = self._keep[i] = []

        h = round(self._hover_t.get(i, 0.0) * 12) / 12.0
        s = round(self._sel_t.get(name, 0.0) * 12) / 12.0
        color = mix(mix(self.bg, theme.HOVER, h), theme.SELECTED, s)
        if color != self.bg:
            m = P(6)
            bgimg = aa.rrect_on(cw - 2 * m, rh - P(4), P(20), color, self.bg)
            ph = ImageTk.PhotoImage(bgimg)
            keep.append(ph)
            cv.create_image(m, y + P(2), image=ph, anchor="nw", tags=tag)

        av = P(AVATAR)
        ax, ay = P(18), y + (rh - av) // 2
        photo = self._avatar_photo(name)
        if photo:
            cv.create_image(ax, ay, image=photo, anchor="nw", tags=tag)
        else:
            ph = ImageTk.PhotoImage(aa.circle(av, theme.avatar_color(name)))
            keep.append(ph)
            cv.create_image(ax, ay, image=ph, anchor="nw", tags=tag)
            cv.create_text(ax + av // 2, ay + av // 2, text=(name or "?")[:1].upper(),
                           font=font(16, True), fill="#FFFFFF", tags=tag)

        tx = ax + av + P(12)
        max_w = cw - tx - P(20)
        cv.create_text(tx, y + P(23), text=self._fit(name, self.f_name, max_w),
                       font=self.f_name, fill=theme.ACCENT_DARK if s > 0.5 else theme.TXT,
                       anchor="w", tags=tag)
        cv.create_text(tx, y + P(43), text="%s 条消息" % format(count, ","),
                       font=self.f_sub, fill=theme.MUTED, anchor="w", tags=tag)
