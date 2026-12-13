# -*- coding: utf-8 -*-
"""抗锯齿形状工厂：用 PIL 超采样绘制圆角矩形 / 圆 / 圆环，缓存后交给 Tk 显示。

Tk Canvas 自带的 oval / polygon 没有抗锯齿，边缘会有明显颗粒感。
这里所有圆角边缘都由 4x 超采样 + 面积平均得到平滑的 alpha 通道。
"""
from collections import OrderedDict

from PIL import Image, ImageChops, ImageDraw

SS = 4
_cache = OrderedDict()
_MAX = 600


def _get(key):
    v = _cache.get(key)
    if v is not None:
        _cache.move_to_end(key)
    return v


def _put(key, val):
    _cache[key] = val
    if len(_cache) > _MAX:
        for _ in range(_MAX // 4):
            _cache.popitem(last=False)
    return val


def rgb(c):
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _quarter(r):
    """左上 1/4 圆（圆心在 (r, r)，半径 r）的 L 蒙版。"""
    key = ("q", r)
    v = _get(key)
    if v is not None:
        return v
    n = 2 * r * SS
    big = Image.new("L", (n, n), 0)
    ImageDraw.Draw(big).ellipse((0, 0, n - 1, n - 1), fill=255)
    full = big.resize((2 * r, 2 * r), Image.BOX)
    return _put(key, full.crop((0, 0, r, r)))


def _radii(radii):
    if isinstance(radii, (int, float)):
        return (radii,) * 4
    return tuple(radii)


def rr_mask(w, h, radii):
    """圆角矩形蒙版；radii 可为单个数或 (左上, 右上, 右下, 左下)。"""
    w, h = max(1, int(w)), max(1, int(h))
    tl, tr, br, bl = [max(0, min(int(r), w // 2, h // 2)) for r in _radii(radii)]
    key = ("m", w, h, tl, tr, br, bl)
    v = _get(key)
    if v is not None:
        return v
    m = Image.new("L", (w, h), 255)
    if tl:
        m.paste(_quarter(tl), (0, 0))
    if tr:
        m.paste(_quarter(tr).transpose(Image.FLIP_LEFT_RIGHT), (w - tr, 0))
    if br:
        m.paste(_quarter(br).transpose(Image.ROTATE_180), (w - br, h - br))
    if bl:
        m.paste(_quarter(bl).transpose(Image.FLIP_TOP_BOTTOM), (0, h - bl))
    return _put(key, m)


def rrect(w, h, radii, fill):
    """抗锯齿圆角矩形（RGBA，边缘透明渐变）。"""
    w, h = max(1, int(w)), max(1, int(h))
    key = ("r", w, h, _radii(radii), fill)
    v = _get(key)
    if v is not None:
        return v
    img = Image.new("RGBA", (w, h), rgb(fill) + (255,))
    img.putalpha(rr_mask(w, h, radii))
    return _put(key, img)


def rrect_on(w, h, radii, fill, bg):
    """直接合成到已知背景色上的不透明圆角矩形（RGB，无 alpha）。
    Tk 显示带 alpha 的大图要逐像素混合，很慢；不透明图走快速通道，滚动明显更跟手。"""
    w, h = max(1, int(w)), max(1, int(h))
    key = ("ro", w, h, _radii(radii), fill, bg)
    v = _get(key)
    if v is not None:
        return v
    img = Image.new("RGB", (w, h), rgb(bg))
    img.paste(rgb(fill), (0, 0, w, h), rr_mask(w, h, radii))
    return _put(key, img)


def ring(w, h, radii, color, ow):
    """抗锯齿圆角描边（中间透明）。"""
    w, h = max(1, int(w)), max(1, int(h))
    key = ("ring", w, h, _radii(radii), color, ow)
    v = _get(key)
    if v is not None:
        return v
    outer = rr_mask(w, h, radii)
    inner = Image.new("L", (w, h), 0)
    ir = tuple(max(0, int(r) - ow) for r in _radii(radii))
    inner.paste(rr_mask(w - 2 * ow, h - 2 * ow, ir), (ow, ow))
    img = Image.new("RGBA", (w, h), rgb(color) + (255,))
    img.putalpha(ImageChops.subtract(outer, inner))
    return _put(key, img)


def corner_tiles(r, outer):
    """四个角的「反向圆角」贴片：颜色为外部背景色，圆弧以内透明。
    把它们盖在纯色画布的四角，就得到抗锯齿的圆角容器。顺序：左上、右上、右下、左下。"""
    key = ("ct", r, outer)
    v = _get(key)
    if v is not None:
        return v
    inv = ImageChops.invert(_quarter(r))
    tl = Image.new("RGBA", (r, r), rgb(outer) + (255,))
    tl.putalpha(inv)
    tiles = (tl,
             tl.transpose(Image.FLIP_LEFT_RIGHT),
             tl.transpose(Image.ROTATE_180),
             tl.transpose(Image.FLIP_TOP_BOTTOM))
    return _put(key, tiles)


def circle(size, fill):
    return rrect(size, size, size // 2, fill)


def rounded_photo(im, w, h, radii):
    """把任意 PIL 图缩放到 (w,h) 并裁成抗锯齿圆角。"""
    im = im.convert("RGBA").resize((max(1, int(w)), max(1, int(h))), Image.LANCZOS)
    a = ImageChops.multiply(im.getchannel("A"), rr_mask(w, h, radii))
    im.putalpha(a)
    return im


def load_rounded(path, w, h, radii):
    """缩略图加载：JPEG 先用 draft 在解码阶段降采样，大图也只需几毫秒。"""
    with Image.open(path) as im:
        try:
            im.draft("RGB", (w * 2, h * 2))
        except Exception:
            pass
        im.load()
        im = im.convert("RGBA")
        if im.width > w * 2 or im.height > h * 2:
            im.thumbnail((w * 2, h * 2), Image.BILINEAR)
        return rounded_photo(im, w, h, radii)


def avatar_img(path, size):
    try:
        with Image.open(path) as im:
            try:
                im.draft("RGB", (size * 2, size * 2))
            except Exception:
                pass
            im.load()
            return rounded_photo(im, size, size, size // 2)
    except Exception:
        return None


def ripple(w, h, radii, cx, cy, rad, color, alpha):
    """水波纹：圆形扩散，并被按钮形状裁剪。"""
    w, h = max(1, int(w)), max(1, int(h))
    s = 2
    m = Image.new("L", (w * s, h * s), 0)
    ImageDraw.Draw(m).ellipse(((cx - rad) * s, (cy - rad) * s, (cx + rad) * s, (cy + rad) * s),
                              fill=max(0, min(255, int(alpha * 255))))
    m = m.resize((w, h), Image.BOX)
    m = ImageChops.multiply(m, rr_mask(w, h, radii))
    img = Image.new("RGBA", (w, h), rgb(color) + (255,))
    img.putalpha(m)
    return img


def arc(size, start, extent, color, width):
    """抗锯齿圆弧（Material 圆形进度条用）。"""
    s = 4
    n = size * s
    big = Image.new("L", (n, n), 0)
    d = ImageDraw.Draw(big)
    w = width * s
    d.arc((w // 2, w // 2, n - 1 - w // 2, n - 1 - w // 2), start, start + extent, fill=255, width=w)
    # 圆头
    import math
    rad = (n - w) / 2.0
    for ang in (start, start + extent):
        x = n / 2.0 + rad * math.cos(math.radians(ang))
        y = n / 2.0 + rad * math.sin(math.radians(ang))
        d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=255)
    m = big.resize((size, size), Image.BOX)
    img = Image.new("RGBA", (size, size), rgb(color) + (255,))
    img.putalpha(m)
    return img


def search_icon(size, color):
    s = 4
    n = size * s
    big = Image.new("L", (n, n), 0)
    d = ImageDraw.Draw(big)
    lw = max(2, int(size * 0.11)) * s
    r = int(n * 0.34)
    cx, cy = int(n * 0.42), int(n * 0.42)
    d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=255, width=lw)
    x0 = cx + int(r * 0.72)
    d.line((x0, x0, int(n * 0.88), int(n * 0.88)), fill=255, width=lw)
    d.ellipse((int(n * 0.88) - lw // 2, int(n * 0.88) - lw // 2,
               int(n * 0.88) + lw // 2, int(n * 0.88) + lw // 2), fill=255)
    m = big.resize((size, size), Image.BOX)
    img = Image.new("RGBA", (size, size), rgb(color) + (255,))
    img.putalpha(m)
    return img


def close_icon(size, color):
    s = 4
    n = size * s
    big = Image.new("L", (n, n), 0)
    d = ImageDraw.Draw(big)
    lw = max(2, int(size * 0.12)) * s
    a, b = int(n * 0.3), int(n * 0.7)
    d.line((a, a, b, b), fill=255, width=lw)
    d.line((a, b, b, a), fill=255, width=lw)
    for x, y in ((a, a), (b, b), (a, b), (b, a)):
        d.ellipse((x - lw // 2, y - lw // 2, x + lw // 2, y + lw // 2), fill=255)
    m = big.resize((size, size), Image.BOX)
    img = Image.new("RGBA", (size, size), rgb(color) + (255,))
    img.putalpha(m)
    return img
