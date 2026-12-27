"""Canvas 自绘聊天视图：气泡、头像、引用、图片、多选与命中检测。

渲染行统一使用 row_model.MessageRow，禁止裸下标访问。"""

import math
import os
import re
import time
import unicodedata
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
import tkinter.font as tkfont

from PIL import Image, ImageTk

import aa
import app_log
import animations as anim
from row_model import as_row
import emoji_sprite
import theme
import wxgf
from soft_scrollbar import SoftScrollbar
from theme import P, font, mix

BUBBLE_MAX = 460
AVATAR = 38
LINE_H = 22
PAD_X = 15
PAD_Y = 10
R_BIG = 20
R_SMALL = 6
IMAGE_MAX_W = 300
IMAGE_MAX_H = 240
EMOJI_RE = re.compile(r"\[([^\[\]]{1,16})\]")


class ChatView(tk.Frame):
    def __init__(self, master, avatar_lookup=None, on_open_image=None,
                 on_context_menu=None, on_selection_change=None,
                 multi_mode_changed=None, bg=theme.SURFACE):
        super().__init__(master, bg=bg)
        self.bg = bg
        self.avatar_lookup = avatar_lookup
        self.on_open_image = on_open_image
        self.on_context_menu = on_context_menu
        self.on_selection_change = on_selection_change
        self.multi_mode_changed = multi_mode_changed
        self.multi_mode = False
        self.selected = set()
        self._anchor = None
        self._context_index = None
        self.items = []
        self.layout = []
        self.total = 0
        app_log.init()
        self._photos = OrderedDict()
        self._photo_limit = 400
        self._keep = {}        
        self._size_cache = {}
        self._converted = {}   
        self._converting = set()
        self._drawn = {}
        self._hover_image = None
        self._empty = None     
        self._spin = None
        self._shape_cache = OrderedDict()
        self._cw = {}          
        self._wrap_cache = {}
        self._emoji_photos = OrderedDict()
        self._loading = set()
        self._pool = ThreadPoolExecutor(max_workers=2)
        self._cfg_job = None
        self._last_w = 0

        self.f_body = tkfont.Font(family=theme.F, size=-P(15))
        self.f_small = tkfont.Font(family=theme.F, size=-P(13))
        self.f_meta = tkfont.Font(family=theme.F, size=-P(12))

        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vbar = SoftScrollbar(self, command=self._on_scroll, width=P(10), bg=bg,
                                  thumb=theme.THUMB, thumb_hover=theme.THUMB_H)
        self.vbar.pack(side="right", fill="y", padx=(0, P(2)))
        self.canvas.configure(yscrollcommand=self.vbar.set)
        self.scroller = anim.SmoothScroll(self.canvas, lambda: self.total, self._render)

        self.canvas.bind("<Configure>", lambda e: self._on_configure())
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", self._on_wheel)
        self.canvas.bind("<Button-5>", self._on_wheel)
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Button-3>", self._on_right_click)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", lambda e: self.canvas.configure(cursor=""))

    def _widths(self, fnt):
        d = self._cw.get(id(fnt))
        if d is None:
            d = self._cw[id(fnt)] = {}
        return d

    def _chw(self, ch, fnt, d):
        """单字符宽度：全角/宽字符与 emoji 在同一字体下等宽，只需测一次样本。

        emoji 直接按全角宽度处理，避免 Tk 字体回退测量（单次可达数百毫秒）。
        """
        w = d.get(ch)
        if w is None:
            cp = ord(ch)
            if cp in (0x200D, 0xFE0E, 0xFE0F):
                w = 0
            elif cp >= 0x1F000 or 0x2600 <= cp <= 0x27BF or \
                    unicodedata.east_asian_width(ch) in ("W", "F"):
                w = d.get("中")
                if w is None:
                    w = d["中"] = fnt.measure("中")
            else:
                w = fnt.measure(ch)
            d[ch] = w
        return w

    def _tw(self, text, fnt):
        d = self._widths(fnt)
        total = 0
        for ch in text:
            total += self._chw(ch, fnt, d)
        return total

    def _wrap(self, text, width, fnt):
        key = (text, width, id(fnt))
        hit = self._wrap_cache.get(key)
        if hit is not None:
            return hit
        d = self._widths(fnt)
        out, line, cur = [], "", 0
        for ch in (text or ""):
            if ch == "\n":
                out.append(line)
                line, cur = "", 0
                continue
            w = self._chw(ch, fnt, d)
            if cur + w > width and line:
                out.append(line)
                line, cur = ch, w
            else:
                line += ch
                cur += w
        if line:
            out.append(line)
        out = out or [""]
        if len(self._wrap_cache) > 6000:
            self._wrap_cache.clear()
        self._wrap_cache[key] = out
        return out

    def _segments(self, text):
        out, pos = [], 0
        for m in EMOJI_RE.finditer(text or ""):
            if m.start() > pos:
                out.append(("text", text[pos:m.start()]))
            name = m.group(1)
            if emoji_sprite.has(name):
                out.append(("emoji", name))
            else:
                out.append(("text", m.group(0)))
            pos = m.end()
        if pos < len(text or ""):
            out.append(("text", text[pos:]))
        return out or [("text", "")]

    @staticmethod
    def _merge_segments(segs):
        out = []
        for kind, value in segs:
            if kind == "text" and out and out[-1][0] == "text":
                out[-1] = ("text", out[-1][1] + value)
            else:
                out.append((kind, value))
        return out

    def _seg_width(self, segs, fnt, emoji_px):
        return sum(emoji_px if kind == "emoji" else self._tw(value, fnt)
                   for kind, value in segs)

    def _wrap_rich(self, text, width, fnt, emoji_px):
        key = ("rich", text, width, id(fnt), emoji_px)
        hit = self._wrap_cache.get(key)
        if hit is not None:
            return hit
        segs = self._segments(text)
        lines, line, cur = [], [], 0
        wd = self._widths(fnt)
        for kind, value in segs:
            if kind == "emoji":
                w = emoji_px
                if cur + w > width and line:
                    lines.append(line)
                    line, cur = [], 0
                line.append((kind, value))
                cur += w
                continue
            for ch in value:
                if ch == "\n":
                    lines.append(line)
                    line, cur = [], 0
                    continue
                w = self._chw(ch, fnt, wd)
                if cur + w > width and line:
                    lines.append(line)
                    line, cur = [], 0
                line.append(("text", ch))
                cur += w
        if line:
            lines.append(line)
        lines = [self._merge_segments(s) for s in lines] or [[("text", "")]]
        if len(self._wrap_cache) > 6000:
            self._wrap_cache.clear()
        self._wrap_cache[key] = lines
        return lines

    def _emoji_photo(self, name, size):
        key = (name, size)
        hit = self._emoji_photos.get(key)
        if hit is not None:
            self._emoji_photos.move_to_end(key)
            return hit
        im = emoji_sprite.image(name, size)
        if im is None:
            return None
        try:
            ph = ImageTk.PhotoImage(im)
        except Exception:
            return None
        self._emoji_photos[key] = ph
        self._emoji_photos.move_to_end(key)
        while len(self._emoji_photos) > 200:
            self._emoji_photos.popitem(last=False)
        return ph

    def _draw_segments(self, cv, keep, tag, segs, x, y, fnt, fill, emoji_px):
        for kind, value in segs:
            if kind == "emoji":
                photo = self._emoji_photo(value, emoji_px)
                if photo:
                    keep.append(photo)
                    cv.create_image(x, y + emoji_px // 2, image=photo,
                                    anchor="w", tags=tag)
                    x += emoji_px
                else:
                    label = "[" + value + "]"
                    cv.create_text(x, y, text=label, font=fnt, fill=fill,
                                   anchor="nw", tags=tag)
                    x += self._tw(label, fnt)
            else:
                cv.create_text(x, y, text=value, font=fnt, fill=fill,
                               anchor="nw", tags=tag)
                x += self._tw(value, fnt)

    def _resolve_media(self, path):
        if not path:
            return ""
        if os.path.splitext(path)[1].lower() != ".wxgf":
            return path
        if path in self._converted:
            return self._converted[path]
        hit = wxgf.resolved(path)
        if hit:
            self._converted[path] = hit
            return hit
        if path not in self._converting:
            self._converting.add(path)

            def work():
                out = wxgf.to_jpeg(path)
                self._converted[path] = out
                self._converting.discard(path)
                self._size_cache.pop(path, None)
                if out:
                    self._size_cache.pop(out, None)
                    try:
                        self.after(0, self._relayout_converted)
                    except Exception as _e:
                        app_log.log.warning('chat_view.py: 忽略异常 %s', _e)
            self._pool.submit(work)
        return ""

    def _relayout_converted(self):
        if not self._drawn:
            return
        self._layout()
        self._render()

    def _image_size(self, path):
        if not path:
            return 0, 0
        real = self._resolve_media(path) or path
        v = self._size_cache.get(real)
        if v is not None:
            return v
        size = self._probe_size(real)
        self._size_cache[real] = size
        return size

    def _probe_size(self, path):
        if not os.path.isfile(path):
            return 0, 0
        if os.path.splitext(path)[1].lower() not in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
            return 0, 0
        try:
            with Image.open(path) as im:
                w, h = im.size
            factor = min(1.0, P(IMAGE_MAX_W) / max(w, 1), P(IMAGE_MAX_H) / max(h, 1))
            return (max(1, int(w * factor)), max(1, int(h * factor)))
        except Exception:
            return 0, 0

    def prefetch(self, items):
        """轻量预取图片尺寸；wxgf 转码由 _resolve_media 在后台线程池限流完成。"""
        n = 0
        for it in items:
            media = as_row(it).media
            if not media or n >= 60:
                continue
            real = self._resolve_media(media) or media
            if real and real not in self._size_cache:
                self._size_cache[real] = self._probe_size(real)
                n += 1

    def _put_photo(self, key, photo):
        self._photos[key] = photo
        self._photos.move_to_end(key)
        while len(self._photos) > self._photo_limit:
            self._photos.popitem(last=False)

    def _get_photo(self, path):
        if path in self._photos:
            self._photos.move_to_end(path)
            return self._photos[path]
        real = self._resolve_media(path)
        if not real:
            return None
        if path not in self._loading:
            self._loading.add(path)
            iw, ih = self._image_size(path)

            def work():
                try:
                    img = aa.load_rounded(real, iw, ih, P(14))
                except Exception:
                    app_log.log.exception("加载图片失败: %s", path)
                    img = None
                try:
                    self.after(0, lambda: self._photo_ready(path, img))
                except Exception:
                    app_log.log.exception("提交图片回调失败")

            self._pool.submit(work)
        return None

    def _photo_ready(self, path, img):
        self._loading.discard(path)
        try:
            self._put_photo(path, ImageTk.PhotoImage(img) if img is not None else None)
        except Exception:
            app_log.log.exception("PhotoImage 转换失败: %s", path)
            self._put_photo(path, None)
        for i in [i for i in list(self._drawn) if i < len(self.layout)
                  and self.layout[i].get("media") == path]:
            self.canvas.delete("m%d" % i)
            self._keep.pop(i, None)
            self._draw(i)

    def _get_avatar(self, name):
        path = self.avatar_lookup(name) if (self.avatar_lookup and name) else None
        if not path:
            return None
        key = "av:" + path
        if key in self._photos:
            return self._photos[key]
        img = aa.avatar_img(path, P(AVATAR))
        photo = ImageTk.PhotoImage(img) if img else None
        self._put_photo(key, photo)
        return photo

    def _hit_image(self, event):
        if self._empty:
            return None
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        for i, g in enumerate(self.layout):
            if not g.get("iw") or g.get("emoji_placeholder") or not g.get("media"):
                continue
            if (g["img_x0"] - P(4) <= x <= g["img_x1"] + P(4)
                    and g["img_y0"] - P(4) <= y <= g["img_y1"] + P(4)):
                return i
        return None

    def _hit_message(self, event):
        if self._empty:
            return None
        y = self.canvas.canvasy(event.y)
        for i, g in enumerate(self.layout):
            if g["y0"] <= y <= g["y1"]:
                return i
        return None

    def _redraw_row(self, i):
        if i in self._drawn:
            self.canvas.delete("m%d" % i)
            del self._drawn[i]
        self._draw(i)
        self._drawn[i] = True

    def _notify_selection(self):
        if self.on_selection_change:
            try:
                self.on_selection_change(len(self.selected))
            except Exception as _e:
                app_log.log.warning('chat_view.py: 忽略异常 %s', _e)
    def toggle_index(self, idx):
        if not self.multi_mode or idx is None or idx >= len(self.items):
            return
        if idx in self.selected:
            self.selected.discard(idx)
        else:
            self.selected.add(idx)
        self._anchor = idx
        self._redraw_row(idx)
        self._notify_selection()

    def _on_click(self, event):
        idx = self._hit_message(event)
        if self.multi_mode:
            self.toggle_index(idx)
            return

        i = self._hit_image(event)
        if i is not None and self.on_open_image:
            self.on_open_image(self.layout[i]["media"])

    def _on_right_click(self, event):
        idx = self._hit_message(event)
        if idx is None:
            return
        self._context_index = idx
        if self.on_context_menu:
            self.on_context_menu(event.x_root, event.y_root, idx)

    def selected_items(self):
        return [self.items[i] for i in sorted(self.selected) if i < len(self.items)]

    def context_item(self):
        idx = getattr(self, "_context_index", None)
        if idx is None or idx >= len(self.items):
            return None
        return self.items[idx]

    def enter_multi_mode(self, idx=None):
        old = set(self.selected)
        self.multi_mode = True
        self.selected = {idx} if idx is not None and idx < len(self.items) else set()
        self._anchor = idx
        self._context_index = idx
        for i in old | self.selected:
            if i < len(self.layout):
                self._redraw_row(i)
        self._notify_selection()
        if self.multi_mode_changed:
            try:
                self.multi_mode_changed(True)
            except Exception as _e:
                app_log.log.warning('chat_view.py: 忽略异常 %s', _e)
    def exit_multi_mode(self):
        old = set(self.selected)
        self.multi_mode = False
        self.selected.clear()
        self._anchor = None
        self._context_index = None
        for i in old:
            if i in self._drawn:
                self._redraw_row(i)
        if self.multi_mode_changed:
            try:
                self.multi_mode_changed(False)
            except Exception as _e:
                app_log.log.warning('chat_view.py: 忽略异常 %s', _e)
    def select_all(self):
        if not self.multi_mode:
            return
        self.selected = set(range(len(self.layout)))
        for i in list(self._drawn):
            self._redraw_row(i)
        self._notify_selection()

    def clear_selection(self):
        old = set(self.selected)
        self.selected.clear()
        self._anchor = None
        for i in old:
            if i in self._drawn:
                self._redraw_row(i)
        self._notify_selection()

    def _on_motion(self, event):
        i = self._hit_image(event)
        if i != self._hover_image:
            self._hover_image = i
            self.canvas.configure(cursor="hand2" if i is not None else "")

    def _on_wheel(self, event):
        if self._empty:
            return "break"
        if event.num == 4:
            dy = -P(90)
        elif event.num == 5:
            dy = P(90)
        else:
            dy = -event.delta / 120.0 * P(90)
        self.scroller.wheel(dy)
        return "break"

    def _on_scroll(self, *args):
        self.scroller.cancel()
        self.canvas.yview(*args)
        self._render()

    def _on_configure(self):
        if self._empty:
            self._draw_empty()
            return
        w = self.canvas.winfo_width()
        if w == self._last_w and self._drawn:
            self._render()
            return
        self._last_w = w
        if self._cfg_job:
            self.after_cancel(self._cfg_job)
        self._cfg_job = self.after(70, self._relayout)

    def _relayout(self):
        self._cfg_job = None
        if self._empty:
            return
        if self.items:
            frac = self.canvas.yview()[0]
            self._layout()
            self._reset_drawn()
            self.canvas.yview_moveto(frac)
        self._render()

    def _reset_drawn(self):
        self.canvas.delete("all")
        self._drawn.clear()
        self._keep.clear()

    def set_items(self, items, animate=True):
        self._stop_spin()
        self._empty = None
        self.items = [as_row(it) for it in items]
        self.selected.clear()
        self._anchor = None
        self._context_index = None
        if self.multi_mode:
            self.multi_mode = False
            if self.multi_mode_changed:
                try:
                    self.multi_mode_changed(False)
                except Exception as _e:
                    app_log.log.warning('chat_view.py: 忽略异常 %s', _e)
        self.scroller.cancel()
        self._reset_drawn()
        self._layout()
        self.canvas.yview_moveto(1.0)
        self._render()
        if animate:
            self._entrance()

    def set_empty(self, title, sub="", loading=False):
        self._stop_spin()
        self.scroller.cancel()
        self.items, self.layout, self.total = [], [], 0
        self._drawn.clear()
        self._empty = (title, sub, loading)
        self.canvas.configure(scrollregion=(0, 0, self.canvas.winfo_width(), self.canvas.winfo_height()))
        self.canvas.yview_moveto(0)
        self._draw_empty(animate=True)

    def _layout(self):
        """按当前宽度计算每条 MessageRow 的 y 坐标、行高与气泡尺寸。

        只访问 MessageRow 命名字段；结果写入 self.layout，供 _render 使用。
        """
        self.layout = []
        cw = self.canvas.winfo_width() or P(800)
        line_h = P(LINE_H)
        emoji_px = min(line_h, P(24))
        emoji_px_small = min(P(20), line_h)
        pad_x, pad_y = P(PAD_X), P(PAD_Y)
        max_bw = max(P(160), min(P(BUBBLE_MAX), cw - P(120)))
        wrap_w = max(P(120), max_bw - 2 * pad_x)
        y = P(10)
        left_limit, right_limit = P(64), cw - P(64)

        for it in self.items:
            day, tm, sender, body, mine, media, is_recall = (
                it.show_day, it.show_time, it.sender, it.text,
                it.mine, it.media, it.is_recall)
            kind, qwho, qorig = it.kind, it.qwho, it.qorig
            if kind == "emoji":
                body = ""
            day_h = P(34) if day else 0

            if kind == "system":
                sys_lines = self._wrap_rich(body, wrap_w, self.f_small, emoji_px_small)
                sys_h = len(sys_lines) * P(20) + P(14)
                self.layout.append({
                    "y0": y, "y1": y + day_h + sys_h + P(8), "kind": "system", "day": day,
                    "day_y": y + P(14) if day else 0, "sys_lines": sys_lines,
                    "sys_y": y + day_h + P(6), "line_h": P(20),
                    "emoji_px": emoji_px_small,
                })
                y += day_h + sys_h + P(8)
                continue

            lines = self._wrap_rich(body, wrap_w, self.f_body, emoji_px) if body else []
            text_h = len(lines) * line_h
            quote_lines, quote_h = [], 0
            if kind == "quote" and (qwho or qorig):
                quote_lines = self._wrap_rich("%s：%s" % (qwho, qorig),
                                              max(P(80), wrap_w - P(22)),
                                              self.f_small, emoji_px_small)
                quote_h = len(quote_lines) * P(20) + P(16) + P(6)

            iw, ih = self._image_size(media)
            emoji_placeholder = kind == "emoji" and not iw
            if emoji_placeholder:
                iw, ih = P(92), P(92)
            has_label = bool(media) and not iw
            media_label = ""
            if has_label:
                media_label = {".silk": "语音消息", ".amr": "语音消息",
                               ".mp4": "视频消息", ".wxgf": "表情加载中…"}.get(
                    os.path.splitext(media)[1].lower(), os.path.basename(media)[:36])
            media_h = ih + P(8) if iw else (line_h if has_label else 0)

            meta = tm or ("" if mine else sender)
            meta_h = P(22) if meta else 0
            bubble_h = max(P(42), text_h + quote_h + media_h + 2 * pad_y)
            extra = P(16) if is_recall else 0
            row_h = day_h + meta_h + bubble_h + P(12) + extra

            cy = y
            day_y = cy + P(14) if day else 0
            cy += day_h
            meta_y = cy + P(2) if meta_h else 0
            cy += meta_h
            by0, by1 = cy, cy + bubble_h
            quote_y = by0 + pad_y
            text_y = quote_y + quote_h
            media_y = text_y + text_h

            text_w = max((self._seg_width(l, self.f_body, emoji_px) for l in lines), default=0)
            quote_w = max((self._seg_width(l, self.f_small, emoji_px_small)
                           for l in quote_lines), default=0)
            need_w = max(
                P(48), text_w + 2 * pad_x,
                quote_w + 2 * pad_x + P(36) if quote_w else 0,
                iw + 2 * pad_x if iw else 0,
                self._tw(media_label, self.f_small) + 2 * pad_x if media_label else 0)
            available = max(P(160), right_limit - left_limit)
            bw = min(max_bw, available, need_w)
            if mine:
                bx1 = right_limit
                bx0 = bx1 - bw
                av_x = bx1 + P(10)
            else:
                bx0 = left_limit
                bx1 = bx0 + bw
                av_x = bx0 - P(10) - P(AVATAR)

            img_x0 = bx0 + max(pad_x, (bw - iw) // 2) if iw else 0
            img_y0 = media_y if iw else 0
            self.layout.append({
                "y0": y, "y1": y + row_h, "day": day, "day_y": day_y,
                "sender": sender, "meta": meta, "meta_y": meta_y,
                "mine": mine, "is_recall": is_recall, "kind": kind,
                "quote_lines": quote_lines, "quote_y": quote_y, "quote_h": quote_h,
                "lines": lines, "text_y": text_y, "line_h": line_h,
                "emoji_px": emoji_px, "quote_emoji_px": emoji_px_small,
                "bx0": bx0, "bx1": bx1, "by0": by0, "by1": by1,
                "av_x": av_x, "av_y": by0,
                "media": media, "iw": iw, "ih": ih,
                "img_x0": img_x0, "img_y0": img_y0,
                "img_x1": img_x0 + iw, "img_y1": img_y0 + ih,
                "has_media_label": has_label, "media_label": media_label,
                "emoji_placeholder": emoji_placeholder,
            })
            y += row_h

        self.total = y + P(8)
        self.canvas.configure(scrollregion=(0, 0, cw, self.total))

    def _render(self):
        if self._empty:
            return
        top = self.canvas.canvasy(0)
        bottom = top + (self.canvas.winfo_height() or P(600))
        need = {i for i, g in enumerate(self.layout)
                if g["y1"] >= top - P(120) and g["y0"] <= bottom + P(120)}
        for i in set(self._drawn) - need:
            self.canvas.delete("m%d" % i)
            self._keep.pop(i, None)
            del self._drawn[i]
        for i in need:
            if i not in self._drawn:
                self._draw(i)
                self._drawn[i] = True

    def _shape(self, keep, w, h, radii, fill, opaque=True):
        key = (w, h, radii if isinstance(radii, int) else tuple(radii), fill, opaque)
        ph = self._shape_cache.get(key)
        if ph is None:
            img = aa.rrect_on(w, h, radii, fill, self.bg) if opaque else aa.rrect(w, h, radii, fill)
            ph = ImageTk.PhotoImage(img)
            self._shape_cache[key] = ph
            if len(self._shape_cache) > 400:
                for _ in range(100):
                    self._shape_cache.popitem(last=False)
        else:
            self._shape_cache.move_to_end(key)
        keep.append(ph)
        return ph

    def _day_pill(self, cv, keep, tag, cw, y, label):
        w = self._tw(label, self.f_meta) + P(28)
        h = P(24)
        ph = self._shape(keep, w, h, h // 2, theme.CONTAINER)
        cv.create_image(cw // 2 - w // 2, y - h // 2, image=ph, anchor="nw", tags=tag)
        cv.create_text(cw // 2, y, text=label, font=self.f_meta, fill=theme.MUTED, tags=tag)

    def _draw(self, i):
        g = self.layout[i]
        tag = "m%d" % i
        cv = self.canvas
        cw = cv.winfo_width() or P(800)
        keep = self._keep[i] = []

        if g["day"]:
            self._day_pill(cv, keep, tag, cw, g["day_y"], g["day"])

        if g["kind"] == "system":
            ty = g["sys_y"]
            ep = g.get("emoji_px", P(20))
            for line in g["sys_lines"]:
                width = self._seg_width(line, self.f_small, ep)
                self._draw_segments(cv, keep, tag, line,
                                    cw // 2 - width // 2, ty,
                                    self.f_small, theme.MUTED, ep)
                ty += g["line_h"]
            return

        mine = g["mine"]
        if g["meta"]:
            cv.create_text(g["bx1"] if mine else g["bx0"], g["meta_y"], text=g["meta"],
                           font=self.f_meta, fill=theme.MUTED,
                           anchor="ne" if mine else "nw", tags=tag)

        who = "我" if mine else (g.get("sender") or "?")
        av = self._get_avatar(who)
        size = P(AVATAR)
        if av:
            cv.create_image(g["av_x"], g["av_y"], image=av, anchor="nw", tags=tag)
        else:
            ph = ImageTk.PhotoImage(aa.circle(size, theme.ACCENT if mine else theme.avatar_color(who)))
            keep.append(ph)
            cv.create_image(g["av_x"], g["av_y"], image=ph, anchor="nw", tags=tag)
            cv.create_text(g["av_x"] + size // 2, g["av_y"] + size // 2,
                           text=(who or "?")[:1].upper(), font=font(15, True),
                           fill="#FFFFFF", tags=tag)

        if g["is_recall"]:
            fill, tc = theme.RECALLED, theme.TXT
        elif mine:
            fill, tc = theme.BUBBLE_ME, theme.BUBBLE_ME_TXT
        else:
            fill, tc = theme.BUBBLE_OTHER, theme.TXT
        big, small = P(R_BIG), P(R_SMALL)
        radii = (big, small, big, big) if mine else (small, big, big, big)
        bw, bh = g["bx1"] - g["bx0"], g["by1"] - g["by0"]
        if i in self.selected:
            cv.create_image(g["bx0"] - P(3), g["by0"] - P(3),
                            image=self._shape(keep, bw + P(6), bh + P(6), radii,
                                              theme.ACCENT, opaque=False),
                            anchor="nw", tags=tag)
        cv.create_image(g["bx0"], g["by0"], image=self._shape(keep, bw, bh, radii, fill),
                        anchor="nw", tags=tag)

        if g.get("quote_h"):
            qx = g["bx0"] + P(PAD_X)
            qy = g["quote_y"]
            qw = bw - 2 * P(PAD_X)
            qh = g["quote_h"] - P(6)
            qfill = theme.QUOTE_ME if mine else theme.QUOTE_OTHER
            cv.create_image(qx, qy, image=self._shape(keep, qw, qh, P(12), qfill, opaque=False),
                            anchor="nw", tags=tag)
            cv.create_image(qx + P(6), qy + P(8),
                            image=self._shape(keep, P(3), qh - P(16), P(1), theme.ACCENT, opaque=False),
                            anchor="nw", tags=tag)
            qty = qy + P(8)
            qep = g.get("quote_emoji_px", P(20))
            for line in g["quote_lines"]:
                self._draw_segments(cv, keep, tag, line, qx + P(16), qty,
                                    self.f_small, theme.TXT2, qep)
                qty += P(20)

        ty = g["text_y"]
        ep = g.get("emoji_px", P(24))
        for line in g["lines"]:
            self._draw_segments(cv, keep, tag, line, g["bx0"] + P(PAD_X), ty,
                                self.f_body, tc, ep)
            ty += g["line_h"]

        if g.get("emoji_placeholder"):
            x0, y0, size = g["img_x0"], g["img_y0"], g["iw"]
            tile = self._shape(keep, size, size, P(18),
                               mix(fill, "#FFFFFF", 0.65), opaque=False)
            cv.create_image(x0, y0, image=tile, anchor="nw", tags=tag)
            cx, cy = x0 + size // 2, y0 + size // 2
            r = int(size * 0.30)
            cv.create_oval(cx - r, cy - r, cx + r, cy + r,
                           outline=tc, width=P(2), tags=tag)
            cv.create_oval(cx - r // 2, cy - r // 4, cx - r // 5, cy,
                           fill=tc, tags=tag)
            cv.create_oval(cx + r // 5, cy, cx + r // 2, cy - r // 4,
                           fill=tc, tags=tag)
            cv.create_arc(cx - r // 2, cy - r // 4, cx + r // 2, cy + r // 2,
                          start=10, extent=160, style="arc", outline=tc,
                          width=P(2), tags=tag)
            cv.create_text(cx, y0 + size - P(10), text="表情", font=self.f_meta,
                           fill=theme.MUTED, tags=tag)
        elif g["iw"] and g["ih"]:
            photo = self._get_photo(g["media"])
            if photo:
                cv.create_image((g["img_x0"] + g["img_x1"]) // 2,
                                (g["img_y0"] + g["img_y1"]) // 2,
                                image=photo, anchor="center", tags=tag)
            else:
                cv.create_image(g["img_x0"], g["img_y0"],
                                image=self._shape(keep, g["iw"], g["ih"], P(14),
                                                  mix(fill, "#FFFFFF", 0.45), opaque=False),
                                anchor="nw", tags=tag)
        elif g["has_media_label"]:
            cv.create_text(g["bx0"] + P(PAD_X), ty, text=g["media_label"],
                           font=self.f_small, fill=theme.MUTED, anchor="nw", tags=tag)

        if g["is_recall"]:
            cv.create_text(g["bx1"] if mine else g["bx0"], g["by1"] + P(3), text="已撤回",
                           font=self.f_meta, fill=theme.ERR,
                           anchor="ne" if mine else "nw", tags=tag)

    def _entrance(self):
        cv = self.canvas
        idxs = sorted(self._drawn, key=lambda i: -self.layout[i]["y0"])
        top = cv.canvasy(0)
        bottom = top + (cv.winfo_height() or P(600))
        vis = [i for i in idxs if self.layout[i]["y1"] >= top and self.layout[i]["y0"] <= bottom][:9]
        off = P(22)
        for k, i in enumerate(vis):
            tag = "m%d" % i
            cv.itemconfigure(tag, state="hidden")
            cv.move(tag, 0, off)
            delay = k * 28

            def go(tag=tag):
                try:
                    cv.itemconfigure(tag, state="normal")
                except Exception:
                    return
                state = {"dy": off}

                def step(e, tag=tag, state=state):
                    nd = off * (1 - e)
                    cv.move(tag, 0, nd - state["dy"])
                    state["dy"] = nd

                anim.animate(cv, 300, step, anim.EMPHASIZED)

            cv.after(delay, go)

    def _stop_spin(self):
        if self._spin is not None:
            self._spin.cancel()
            self._spin = None

    def _draw_empty(self, animate=False):
        cv = self.canvas
        cv.delete("all")
        self._keep.clear()
        self._stop_spin()
        if not self._empty:
            return
        title, sub, loading = self._empty
        w = cv.winfo_width() or P(760)
        h = cv.winfo_height() or P(520)
        keep = self._keep["empty"] = []
        box_w = min(w - P(48), P(460))
        box_h = P(190) if sub else P(150)
        x0, y0 = (w - box_w) // 2, (h - box_h) // 2 - P(10)
        ph = ImageTk.PhotoImage(aa.rrect_on(box_w, box_h, P(28), theme.CONTAINER, self.bg))
        keep.append(ph)
        cv.create_image(x0, y0, image=ph, anchor="nw", tags="empty")
        cx, cy = w // 2, y0 + P(54)
        if loading:
            self._start_spin(cx, cy)
        else:
            r = P(24)
            ph2 = ImageTk.PhotoImage(aa.circle(2 * r, theme.SELECTED))
            keep.append(ph2)
            cv.create_image(cx - r, cy - r, image=ph2, anchor="nw", tags="empty")
            bw, bh = P(22), P(16)
            ph3 = ImageTk.PhotoImage(aa.rrect(bw, bh, (P(8), P(8), P(8), P(2)), theme.ACCENT))
            keep.append(ph3)
            cv.create_image(cx - bw // 2, cy - bh // 2, image=ph3, anchor="nw", tags="empty")
        cv.create_text(w // 2, y0 + P(106), text=title, font=font(17, True),
                       fill=theme.TXT, tags="empty")
        if sub:
            cv.create_text(w // 2, y0 + P(140), text=sub, font=font(13),
                           fill=theme.MUTED, tags="empty", width=box_w - P(40), justify="center")
        if animate:
            off = P(18)
            cv.itemconfigure("empty", state="hidden")
            cv.move("empty", 0, off)
            state = {"dy": off}

            def start():
                cv.itemconfigure("empty", state="normal")

            def step(e):
                nd = off * (1 - e)
                cv.move("empty", 0, nd - state["dy"])
                state["dy"] = nd

            cv.after(30, start)
            self.after(30, lambda: anim.animate(cv, 320, step, anim.EMPHASIZED))

    def _start_spin(self, cx, cy):
        cv = self.canvas
        size = P(44)
        photo = {"p": None}
        item = cv.create_image(cx - size // 2, cy - size // 2, anchor="nw", tags="empty")
        t0 = time.perf_counter()

        def step(_e):
            t = time.perf_counter() - t0
            rot = (t * 300) % 360
            ph = (t % 1.4) / 1.4
            ext = 40 + 220 * (0.5 - 0.5 * math.cos(ph * 2 * math.pi))
            img = aa.arc(size, rot, ext, theme.ACCENT, max(3, P(4)))
            photo["p"] = ImageTk.PhotoImage(img)
            try:
                cv.itemconfigure(item, image=photo["p"])
            except Exception as _e:
                app_log.log.warning('chat_view.py: 忽略异常 %s', _e)
        def loop():
            if self._spin is None:
                return
            self._spin = anim.animate(cv, 100000, step, anim.LINEAR)

        self._spin = anim.animate(cv, 100000, step, anim.LINEAR)

    def destroy(self):
        self._stop_spin()
        self.scroller.cancel()
        if self._cfg_job is not None:
            try:
                self.after_cancel(self._cfg_job)
            except tk.TclError:
                pass
            self._cfg_job = None
        self._loading.clear()
        self._pool.shutdown(wait=False, cancel_futures=True)
        super().destroy()
