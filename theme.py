# -*- coding: utf-8 -*-
"""设计令牌（Material 3 风格浅蓝主题）+ DPI / 缩放 + 统一字体。

必须在创建 Tk 窗口之前 import，这样 DPI 感知才会生效，避免 Windows 拉伸位图产生颗粒感。
所有字号都用「像素」定义（Tk 里负数字号 = 像素），所以聊天区、标签、按钮的文字大小体系完全一致。
"""
import os


def _enable_dpi_awareness():
    if os.name != "nt":
        return 1.0
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
        try:
            dpi = ctypes.windll.user32.GetDpiForSystem()
        except Exception:
            dpi = 96
        return max(1.0, float(dpi) / 96.0)
    except Exception:
        return 1.0


UI_SCALE = _enable_dpi_awareness()
DENSITY = 0.9
SCALE = UI_SCALE * DENSITY


def P(value):
    """逻辑像素 → 物理像素。"""
    return max(1, int(round(float(value) * SCALE)))


F = "Microsoft YaHei UI"


def font(size, bold=False):
    """size 为逻辑像素；返回 Tk 字体元组（负数 = 像素）。"""
    return (F, -P(size), "bold") if bold else (F, -P(size))


# ---------- 颜色 ----------
BG = "#EDF2FA"            # 应用背景：带一点蓝的浅灰
SURFACE = "#FBFCFF"       # 卡片：柔和的白，不是纯白
CONTAINER = "#EEF3FA"     # 卡片内的次级容器（搜索框、数据块）
CONTAINER_HI = "#E1EAF7"
HOVER = "#EEF3FB"         # 列表悬停
SELECTED = "#D3E3FD"      # 选中 / 主色容器
ACCENT = "#0B57D0"
ACCENT_DARK = "#062E6F"
ACCENT_SOFT = "#A8C7FA"
TXT = "#1F2430"
TXT2 = "#444B58"
MUTED = "#6A7384"
OUTLINE = "#DDE4EF"
THUMB = "#CBD5E6"
THUMB_H = "#AEBBD3"

BUBBLE_ME = "#D3E3FD"
BUBBLE_ME_TXT = "#062E6F"
BUBBLE_OTHER = "#EEF3FA"
QUOTE_ME = "#E7F0FE"
QUOTE_OTHER = "#FFFFFF"
RECALLED = "#FCE8E6"

OK = "#137333"
ERR = "#B3261E"
WARN = "#B06000"

AVATAR_COLORS = ["#4F86F7", "#E8665D", "#F2A33A", "#3FAE6A",
                 "#8B6CEF", "#2BA5B8", "#EA7A4B", "#B05BD1"]


def avatar_color(name):
    return AVATAR_COLORS[sum(map(ord, name or "?")) % len(AVATAR_COLORS)]


def _rgb(c):
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def mix(c1, c2, t):
    """#RRGGBB 线性插值。"""
    try:
        t = max(0.0, min(1.0, float(t)))
        a, b = _rgb(c1), _rgb(c2)
        return "#%02x%02x%02x" % tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))
    except Exception:
        return c2
