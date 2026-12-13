# -*- coding: utf-8 -*-
"""自绘控件：抗锯齿圆角卡片、按钮（含水波纹）、搜索框、分段控件、进度条。

做法：控件本身是一块纯色画布，四个角盖上「反向圆角」贴片（aa.corner_tiles），
圆弧边缘由 PIL 超采样生成，所以没有颗粒感；颜色变化（悬停、聚焦）只需改画布底色，非常流畅。
"""
import tkinter as tk
import tkinter.font as tkfont

from PIL import ImageTk

import aa
import animations as anim
import theme
from theme import P, font, mix


class RoundBase(tk.Canvas):
    def __init__(self, master, fill, radius_px, outer, **kw):
        super().__init__(master, bg=fill, highlightthickness=0, bd=0, **kw)
        self.fill = fill
        self.radius = int(radius_px)
        self.outer = outer
        self._tile_key = None
        self._tile_ids = []
        self._tile_photos = []
        self.bind("<Configure>", self._place_tiles, add="+")

    def set_fill(self, color):
        self.fill = color
        self.configure(bg=color)

    def set_outer(self, color):
        self.outer = color
        self._tile_key = None
        self._place_tiles()

    def _place_tiles(self, _e=None):
        w, h = self.winfo_width(), self.winfo_height()
        r = min(self.radius, w // 2, h // 2)
        if r < 1 or w < 3 or h < 3:
            return
        pos = ((0, 0), (w - r, 0), (w - r, h - r), (0, h - r))
        key = (r, self.outer)
        if key != self._tile_key:
            for i in self._tile_ids:
                self.delete(i)
            tiles = aa.corner_tiles(r, self.outer)
            self._tile_photos = [ImageTk.PhotoImage(t) for t in tiles]
            self._tile_ids = [self.create_image(x, y, image=ph, anchor="nw", tags="corner")
                              for (x, y), ph in zip(pos, self._tile_photos)]
            self._tile_key = key
        else:
            for i, (x, y) in zip(self._tile_ids, pos):
                self.coords(i, x, y)
        self.tag_raise("corner")


class Card(RoundBase):
    """圆角卡片；子控件放在 .body 里（背景色与卡片一致）。"""

    def __init__(self, master, fill=theme.SURFACE, radius=24, outer=theme.BG,
                 width=None, height=None):
        super().__init__(master, fill, P(radius), outer,
                         width=width or P(100), height=height or P(60))
        self.body = tk.Frame(self, bg=fill)
        self._inset = int(self.radius * 0.30) + 1
        self._win = self.create_window(self._inset, self._inset, window=self.body, anchor="nw")
        self.bind("<Configure>", self._layout_body, add="+")

    def _layout_body(self, e):
        self.itemconfigure(self._win, width=max(1, e.width - 2 * self._inset),
                           height=max(1, e.height - 2 * self._inset))

    def fit_height(self):
        """按内容自适应高度（用于不拉伸的卡片）。"""
        self.update_idletasks()
        self.configure(height=self.body.winfo_reqheight() + 2 * self._inset)


def lbl(parent, text="", size=14, bold=False, fg=theme.TXT, bg=None, anchor="w", **kw):
    bg = bg if bg is not None else parent.cget("bg")
    return tk.Label(parent, text=text, font=font(size, bold), fg=fg, bg=bg,
                    anchor=anchor, bd=0, highlightthickness=0, **kw)


def dot(parent, color, size=8, bg=None):
    bg = bg if bg is not None else parent.cget("bg")
    ph = ImageTk.PhotoImage(aa.circle(P(size), color))
    l = tk.Label(parent, image=ph, bd=0, highlightthickness=0, bg=bg)
    l._photo = ph
    return l


def badge(parent, text, size, fill, fg, bg, radius, font_size=16):
    s = P(size)
    c = tk.Canvas(parent, width=s, height=s, bg=bg, highlightthickness=0, bd=0)
    c._photo = ImageTk.PhotoImage(aa.rrect(s, s, P(radius), fill))
    c.create_image(0, 0, image=c._photo, anchor="nw")
    c.create_text(s // 2, s // 2, text=text, font=font(font_size, True), fill=fg)
    return c


class Button(RoundBase):
    STYLES = {
        "filled": dict(fill=theme.ACCENT, fg="#FFFFFF", hover="#FFFFFF", hover_a=0.10,
                       ripple="#FFFFFF", ripple_a=0.30),
        "tonal": dict(fill=theme.SELECTED, fg=theme.ACCENT_DARK, hover=theme.ACCENT, hover_a=0.08,
                      ripple=theme.ACCENT, ripple_a=0.20),
    }

    def __init__(self, master, text, command=None, kind="filled", height=40,
                 outer=theme.SURFACE, width=None, size=14):
        st = self.STYLES[kind]
        self.st = st
        super().__init__(master, st["fill"], P(height) // 2, outer,
                         width=width or P(100), height=P(height))
        self.command = command
        self.base = st["fill"]
        self.disabled = False
        self._inside = False
        self._rip_photo = None
        self._rip_id = None
        self._txt = self.create_text(0, 0, text=text, font=font(size, True), fill=st["fg"])
        self.configure(cursor="hand2")
        self.bind("<Configure>", self._center, add="+")
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)

    def _center(self, e):
        self.coords(self._txt, e.width // 2, e.height // 2)
        self.tag_raise(self._txt)

    def set_text(self, text):
        self.itemconfigure(self._txt, text=text)

    def set_disabled(self, flag):
        self.disabled = bool(flag)
        if flag:
            self.base = mix(self.outer, theme.TXT, 0.10)
            self.itemconfigure(self._txt, fill=mix(self.outer, theme.TXT, 0.38))
            self.configure(cursor="")
        else:
            self.base = self.st["fill"]
            self.itemconfigure(self._txt, fill=self.st["fg"])
            self.configure(cursor="hand2")
        self.set_fill(self.base)

    def _tween_to(self, target, dur=130):
        start = self.fill
        anim.animate(self, dur, lambda e: self.set_fill(mix(start, target, e)),
                     anim.STANDARD, key="fill")

    def _hover_color(self):
        return mix(self.base, self.st["hover"], self.st["hover_a"])

    def _enter(self, _e):
        self._inside = True
        if not self.disabled:
            self._tween_to(self._hover_color())

    def _leave(self, _e):
        self._inside = False
        if not self.disabled:
            self._tween_to(self.base)

    def _press(self, e):
        if self.disabled:
            return
        w, h = self.winfo_width(), self.winfo_height()
        far = max(((e.x) ** 2 + (e.y) ** 2) ** 0.5, ((w - e.x) ** 2 + (e.y) ** 2) ** 0.5,
                  ((e.x) ** 2 + (h - e.y) ** 2) ** 0.5, ((w - e.x) ** 2 + (h - e.y) ** 2) ** 0.5)
        r = min(self.radius, w // 2, h // 2)

        def step(p):
            img = aa.ripple(w, h, r, e.x, e.y, far * p, self.st["ripple"],
                            self.st["ripple_a"] * (1 - 0.85 * p))
            self._rip_photo = ImageTk.PhotoImage(img)
            if self._rip_id is None:
                self._rip_id = self.create_image(0, 0, image=self._rip_photo, anchor="nw")
            else:
                self.itemconfigure(self._rip_id, image=self._rip_photo)
            self.tag_raise("corner")
            self.tag_raise(self._txt)

        def done():
            if self._rip_id is not None:
                self.delete(self._rip_id)
                self._rip_id = None

        anim.animate(self, 420, step, anim.STANDARD, done=done, key="ripple")

    def _release(self, e):
        if self.disabled or not self.command:
            return
        if 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            self.command()


class SearchBar(RoundBase):
    def __init__(self, master, placeholder="搜索", on_change=None, outer=theme.SURFACE, height=42):
        h = P(height)
        super().__init__(master, theme.CONTAINER, h // 2, outer, width=P(100), height=h)
        self.on_change = on_change
        self.placeholder = placeholder
        self.h = h
        self._ring_id = None
        self._ring_photo = None
        self._focus = False
        self._ph_on = False
        isz = P(18)
        self._icon = ImageTk.PhotoImage(aa.search_icon(isz, theme.MUTED))
        self.create_image(h // 2 + P(2), h // 2, image=self._icon)
        self.entry = tk.Entry(self, bd=0, relief="flat", bg=theme.CONTAINER, fg=theme.TXT,
                              insertbackground=theme.ACCENT, font=font(14),
                              highlightthickness=0, selectbackground=theme.SELECTED,
                              selectforeground=theme.ACCENT_DARK)
        self._win = self.create_window(h // 2 + P(18), h // 2, window=self.entry, anchor="w")
        csz = P(18)
        self._clear_photo = ImageTk.PhotoImage(aa.close_icon(csz, theme.MUTED))
        self._clear = self.create_image(0, h // 2, image=self._clear_photo, anchor="e", state="hidden")
        self.tag_bind(self._clear, "<Button-1>", lambda e: self.clear())
        self.bind("<Button-1>", lambda e: self.entry.focus_set(), add="+")
        self.bind("<Configure>", self._layout, add="+")
        self.entry.bind("<FocusIn>", self._focus_in)
        self.entry.bind("<FocusOut>", self._focus_out)
        self.entry.bind("<KeyRelease>", self._changed)
        self._show_placeholder()

    # 占位符直接写在输入框里（灰色），获得焦点时清掉
    def _show_placeholder(self):
        self._ph_on = True
        self.entry.delete(0, "end")
        self.entry.insert(0, self.placeholder)
        self.entry.configure(fg=theme.MUTED)

    def _hide_placeholder(self):
        if self._ph_on:
            self._ph_on = False
            self.entry.delete(0, "end")
            self.entry.configure(fg=theme.TXT)

    def _focus_in(self, _e):
        self._hide_placeholder()
        self._set_focus(True)

    def _focus_out(self, _e):
        if not self.entry.get():
            self._show_placeholder()
        self._set_focus(False)

    def _layout(self, e):
        w = e.width
        self.itemconfigure(self._win, width=max(10, w - self.h // 2 - P(18) - P(40)))
        self.coords(self._clear, w - P(14), self.h // 2)
        self._draw_ring(self._ring_t if self._focus else 0.0)
        self.tag_raise("corner")

    _ring_t = 0.0

    def _draw_ring(self, t):
        self._ring_t = t
        w, h = self.winfo_width(), self.winfo_height()
        if self._ring_id is not None:
            self.delete(self._ring_id)
            self._ring_id = None
        if t <= 0.02 or w < 4:
            return
        q = round(t * 5) / 5.0
        color = mix(self.fill, theme.ACCENT, q)
        self._ring_photo = ImageTk.PhotoImage(aa.ring(w, h, min(self.radius, h // 2), color, max(2, P(2))))
        self._ring_id = self.create_image(0, 0, image=self._ring_photo, anchor="nw")
        self.tag_lower(self._ring_id)
        self.tag_raise("corner")

    def _set_focus(self, flag):
        self._focus = flag
        start_fill = self.fill
        target = "#FFFFFF" if flag else theme.CONTAINER
        start_t = self._ring_t
        goal_t = 1.0 if flag else 0.0

        def step(e):
            c = mix(start_fill, target, e)
            self.set_fill(c)
            self.entry.configure(bg=c)
            self._draw_ring(start_t + (goal_t - start_t) * e)

        anim.animate(self, 180, step, anim.STANDARD, key="focus")

    def _changed(self, _e=None):
        has = bool(self.get())
        self.itemconfigure(self._clear, state="normal" if has else "hidden")
        if self.on_change:
            self.on_change()

    def get(self):
        return "" if self._ph_on else self.entry.get()

    def clear(self):
        self._hide_placeholder()
        self.entry.delete(0, "end")
        self._changed()
        self.entry.focus_set()


class Segmented(RoundBase):
    def __init__(self, master, values, command=None, outer=theme.SURFACE, height=36, seg_w=64):
        h = P(height)
        super().__init__(master, theme.CONTAINER, h // 2, outer,
                         width=P(seg_w) * len(values), height=h)
        self.values = list(values)
        self.command = command
        self.index = 0
        self.seg_w = P(seg_w)
        self.h = h
        self._pad = P(3)
        self._ind_x = float(self._pad)
        self._ind_photo = None
        self._ind = None
        self._texts = []
        for i, v in enumerate(self.values):
            self._texts.append(self.create_text(0, h // 2, text=v, font=font(13, True),
                                                fill=theme.ACCENT_DARK if i == 0 else theme.MUTED))
        self.configure(cursor="hand2")
        self.bind("<Configure>", self._layout, add="+")
        self.bind("<Button-1>", self._click)

    def get(self):
        return self.values[self.index]

    def _target_x(self, i):
        return self._pad + i * self._sw()

    def _sw(self):
        return (self.winfo_width() or self.seg_w * len(self.values)) / float(len(self.values))

    def _layout(self, _e=None):
        w = self.winfo_width()
        if w < 4:
            return
        sw = self._sw()
        iw, ih = int(sw - 2 * self._pad), self.h - 2 * self._pad
        self._ind_photo = ImageTk.PhotoImage(aa.rrect(iw, ih, ih // 2, theme.SELECTED))
        if self._ind is None:
            self._ind = self.create_image(self._target_x(self.index), self._pad,
                                          image=self._ind_photo, anchor="nw")
        else:
            self.itemconfigure(self._ind, image=self._ind_photo)
        self._ind_x = self._target_x(self.index)
        self.coords(self._ind, self._ind_x, self._pad)
        for i, t in enumerate(self._texts):
            self.coords(t, sw * i + sw / 2, self.h // 2)
        self.tag_raise("corner")
        for t in self._texts:
            self.tag_raise(t)

    def _click(self, e):
        i = int(e.x // self._sw())
        self.select(max(0, min(len(self.values) - 1, i)), fire=True)

    def select(self, i, fire=False):
        if i == self.index:
            return
        old = self.index
        self.index = i
        start = self._ind_x
        goal = self._target_x(i)

        def step(p):
            self._ind_x = start + (goal - start) * p
            self.coords(self._ind, self._ind_x, self._pad)
            self.itemconfigure(self._texts[i], fill=mix(theme.MUTED, theme.ACCENT_DARK, p))
            self.itemconfigure(self._texts[old], fill=mix(theme.ACCENT_DARK, theme.MUTED, p))

        anim.animate(self, 280, step, anim.STANDARD, key="seg")
        if fire and self.command:
            self.command(self.values[i])


class IndeterminateBar(tk.Canvas):
    """Material 线性不确定进度条：空闲时完全透明。"""

    def __init__(self, master, bg, height=4, color=theme.ACCENT, track=theme.SELECTED):
        super().__init__(master, bg=bg, height=P(height), width=P(40),
                         highlightthickness=0, bd=0)
        self.parent_bg = bg
        self.color, self.track = color, track
        self.h = P(height)
        self.running = False
        self._photo = None
        self._seg = None
        self._t0 = 0

    def start(self):
        if self.running:
            return
        self.running = True
        self.configure(bg=self.track)
        self._loop()

    def stop(self):
        self.running = False
        self.delete("all")
        self.configure(bg=self.parent_bg)

    def _loop(self):
        if not self.running:
            return

        def step(e):
            if not self.running:
                return
            w = self.winfo_width()
            sw = int(w * 0.34)
            if w < 8 or sw < 4:
                return
            x = -sw + (w + sw) * e
            self._photo = ImageTk.PhotoImage(aa.rrect(sw, self.h, self.h // 2, self.color))
            if self._seg is None or not self.find_withtag("seg"):
                self._seg = self.create_image(x, 0, image=self._photo, anchor="nw", tags="seg")
            else:
                self.itemconfigure(self._seg, image=self._photo)
                self.coords(self._seg, x, 0)

        anim.animate(self, 1300, step, anim.STANDARD,
                     done=lambda: self.running and self.after(30, self._loop), key="bar")
