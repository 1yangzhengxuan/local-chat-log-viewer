# -*- coding: utf-8 -*-
"""图片查看窗口：淡入、滚轮以光标为中心平滑缩放、拖动平移、适应窗口、ESC 关闭。"""
import os
import tkinter as tk
from tkinter import messagebox

from PIL import Image, ImageTk

import aa
import animations as anim
import theme
import wxgf
from theme import P, font, mix

BG = "#E9EEF6"


class ImageViewer(tk.Toplevel):
    def __init__(self, master, path):
        super().__init__(master)
        self.path = path
        self.original = Image.open(path).convert("RGBA")
        self.scale = 1.0
        self.fit_scale = 1.0
        self.ox = self.oy = None
        self.drag = None
        self.photo = None
        self._busy = False

        self.configure(bg=BG)
        self.title("图片查看")
        self.transient(master)
        self._place_window(master)
        self._build_header()
        self._build_canvas()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda e: self.destroy())
        anim.fade_in(self, 200)
        self.after(40, lambda: self._fit(animated=False))

    def _place_window(self, master):
        sw = master.winfo_screenwidth() or P(1280)
        sh = master.winfo_screenheight() or P(800)
        w = max(P(520), min(sw - P(80), P(1020)))
        h = max(P(400), min(sh - P(80), P(700)))
        self.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2)}")

    def _build_header(self):
        head = tk.Frame(self, bg=theme.SURFACE, height=P(52))
        head.pack(fill="x", side="top")
        head.pack_propagate(False)
        self.title_var = tk.StringVar(value="图片查看")
        tk.Label(head, textvariable=self.title_var, font=font(14, True), fg=theme.TXT,
                 bg=theme.SURFACE).pack(side="left", padx=P(20))
        actions = tk.Frame(head, bg=theme.SURFACE)
        actions.pack(side="right", padx=P(10))
        for text, cmd in (("−", lambda: self._zoom_by(1 / 1.25)), ("+", lambda: self._zoom_by(1.25)),
                          ("适应窗口", lambda: self._fit(True)), ("关闭", self.destroy)):
            self._text_button(actions, text, cmd)

    def _text_button(self, parent, text, cmd):
        btn = tk.Label(parent, text=text, font=font(13, True), fg=theme.ACCENT, bg=theme.SURFACE,
                       cursor="hand2", padx=P(14), pady=P(7))
        btn.pack(side="left", padx=P(2))

        def tween(target):
            start = btn.cget("bg")
            anim.animate(btn, 120, lambda e: btn.configure(bg=mix(start, target, e)),
                         anim.STANDARD, key="bg")

        btn.bind("<Button-1>", lambda e: cmd())
        btn.bind("<Enter>", lambda e: tween(mix(theme.SURFACE, theme.ACCENT, 0.10)))
        btn.bind("<Leave>", lambda e: tween(theme.SURFACE))

    def _build_canvas(self):
        foot = tk.Frame(self, bg=theme.SURFACE, height=P(30))
        foot.pack(fill="x", side="bottom")
        foot.pack_propagate(False)
        tk.Label(foot, text="滚轮缩放 · 拖拽移动 · ESC 关闭", font=font(12), fg=theme.MUTED,
                 bg=theme.SURFACE).pack(side="left", padx=P(20))
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", lambda e: self._zoom_by(1.15, e.x, e.y))
        self.canvas.bind("<Button-5>", lambda e: self._zoom_by(1 / 1.15, e.x, e.y))
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", lambda e: self._render(True))
        self.canvas.bind("<Configure>", lambda e: self._render())

    # ---------- 渲染 ----------
    def _render(self, quality=True):
        cv = self.canvas
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 2 or h < 2:
            return
        if self.ox is None:
            self.ox, self.oy = w / 2, h / 2
        sw = max(1, int(self.original.width * self.scale))
        sh = max(1, int(self.original.height * self.scale))
        method = Image.LANCZOS if quality else Image.BILINEAR
        im = self.original if (sw, sh) == self.original.size else self.original.resize((sw, sh), method)
        if sw <= 2400 and sh <= 2400:
            im = aa.rounded_photo(im, sw, sh, P(12))
        self.photo = ImageTk.PhotoImage(im)
        cv.delete("all")
        cv.create_image(self.ox, self.oy, image=self.photo, anchor="center")
        self.title_var.set(f"图片查看 · {self.original.width}×{self.original.height} · "
                           f"{int(self.scale * 100)}%")

    def _fit(self, animated=True):
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        if w < 2 or h < 2:
            self.after(40, lambda: self._fit(animated))
            return
        sx = (w - P(64)) / max(1, self.original.width)
        sy = (h - P(64)) / max(1, self.original.height)
        self.fit_scale = max(0.05, min(2.0, sx, sy))
        self._animate_to(self.fit_scale, w / 2, h / 2, animated)

    def _animate_to(self, scale, cx, cy, animated=True):
        """把视图平滑过渡到 (scale, 中心点 cx,cy)。"""
        s0, x0, y0 = self.scale, self.ox if self.ox is not None else cx, \
            self.oy if self.oy is not None else cy
        if not animated:
            self.scale, self.ox, self.oy = scale, cx, cy
            self._render()
            return

        def step(e):
            self.scale = s0 + (scale - s0) * e
            self.ox = x0 + (cx - x0) * e
            self.oy = y0 + (cy - y0) * e
            self._render(quality=False)

        anim.animate(self.canvas, 260, step, anim.STANDARD,
                     done=lambda: self._render(True), key="view")

    def _zoom_by(self, factor, px=None, py=None):
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        px = w / 2 if px is None else px
        py = h / 2 if py is None else py
        target = max(0.05, min(10.0, self.scale * factor))
        real = target / self.scale
        nx = px + (self.ox - px) * real
        ny = py + (self.oy - py) * real
        self._animate_to(target, nx, ny, True)

    def _on_wheel(self, event):
        self._zoom_by(1.2 if event.delta > 0 else 1 / 1.2, event.x, event.y)

    def _on_press(self, event):
        self.drag = (event.x, event.y)

    def _on_drag(self, event):
        if not self.drag:
            return
        self.ox += event.x - self.drag[0]
        self.oy += event.y - self.drag[1]
        self.drag = (event.x, event.y)
        self._render(quality=False)


def open_image(master, path):
    if not path:
        return
    real = wxgf.resolved(path) or wxgf.to_jpeg(path) or path
    if not os.path.isfile(real):
        return
    try:
        ImageViewer(master, real)
    except Exception as e:
        messagebox.showwarning("图片查看失败", str(e), parent=master)
