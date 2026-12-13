# -*- coding: utf-8 -*-
"""细圆角滚动条：Canvas 自绘，可直接替代 tk.Scrollbar（set / command 接口一致）。"""
import tkinter as tk


class SoftScrollbar(tk.Canvas):
    def __init__(self, master, command=None, width=10, bg="#FFFFFF",
                 thumb="#CBD5E6", thumb_hover="#AEBBD3", min_len=32, **kw):
        super().__init__(master, width=width, bg=bg, highlightthickness=0, bd=0, **kw)
        self.command = command
        self.thumb = thumb
        self.thumb_hover = thumb_hover
        self.min_len = min_len
        self.lo, self.hi = 0.0, 1.0
        self._hover = False
        self._drag = None
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._motion)
        self.bind("<ButtonRelease-1>", lambda e: setattr(self, "_drag", None))
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))

    def set(self, lo, hi):
        self.lo, self.hi = float(lo), float(hi)
        self._draw()

    def _set_hover(self, flag):
        if self._hover != flag:
            self._hover = flag
            self._draw()

    def _geometry(self):
        h = max(1, self.winfo_height())
        pad = 3
        span = max(1, h - 2 * pad)
        y0 = pad + self.lo * span
        y1 = pad + self.hi * span
        if y1 - y0 < self.min_len:
            y1 = min(h - pad, y0 + self.min_len)
            y0 = max(pad, y1 - self.min_len)
        return pad, span, y0, y1

    def _draw(self):
        self.delete("all")
        if self.hi - self.lo >= 0.9999:
            return
        w = max(1, self.winfo_width())
        _, _, y0, y1 = self._geometry()
        tw = max(3, w - 5)
        r = tw / 2.0
        self.create_line(w / 2.0, y0 + r, w / 2.0, max(y0 + r, y1 - r),
                         width=tw, capstyle="round",
                         fill=self.thumb_hover if (self._hover or self._drag) else self.thumb)

    def _press(self, e):
        if not self.command or self.hi - self.lo >= 0.9999:
            return
        pad, span, y0, y1 = self._geometry()
        if not (y0 <= e.y <= y1):
            size = self.hi - self.lo
            target = (e.y - pad) / span - size / 2
            target = max(0.0, min(1.0 - size, target))
            self.command("moveto", target)
            self.lo, self.hi = target, target + size
        self._drag = (e.y, self.lo)
        self._draw()

    def _motion(self, e):
        if not self._drag or not self.command:
            return
        pad, span, _, _ = self._geometry()
        size = self.hi - self.lo
        target = self._drag[1] + (e.y - self._drag[0]) / span
        target = max(0.0, min(1.0 - size, target))
        self.command("moveto", target)
