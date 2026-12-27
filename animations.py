"""轻量动效：淡入、按压脉冲、数值计数与平滑滚动。"""

import math
import time
import app_log


FRAME_MS = 15


def _bezier(x1, y1, x2, y2):
    def f(t):
        if t <= 0:
            return 0.0
        if t >= 1:
            return 1.0
        lo, hi, s = 0.0, 1.0, t
        for _ in range(24):
            x = 3 * (1 - s) ** 2 * s * x1 + 3 * (1 - s) * s * s * x2 + s ** 3
            if abs(x - t) < 1e-4:
                break
            if x < t:
                lo = s
            else:
                hi = s
            s = (lo + hi) / 2
        return 3 * (1 - s) ** 2 * s * y1 + 3 * (1 - s) * s * s * y2 + s ** 3
    return f


STANDARD = _bezier(0.2, 0.0, 0.0, 1.0)        
EMPHASIZED = _bezier(0.05, 0.7, 0.1, 1.0)     
ACCEL = _bezier(0.3, 0.0, 0.8, 0.15)
LINEAR = lambda t: t


def ease_out(t):
    t = max(0.0, min(1.0, float(t)))
    return 1 - (1 - t) ** 3


class _Anim:
    def __init__(self, widget, duration, step, easing, done):
        self.w = widget
        self.dur = max(1, duration) / 1000.0
        self.step = step
        self.easing = easing
        self.done = done
        self.cancelled = False
        self.job = None
        self.t0 = time.perf_counter()

    def start(self):
        self._tick()
        return self

    def _tick(self):
        if self.cancelled:
            return
        try:
            if not self.w.winfo_exists():
                return
        except Exception:
            return
        p = (time.perf_counter() - self.t0) / self.dur
        try:
            if p >= 1.0:
                self.step(1.0)
                self.cancelled = True
                if self.done:
                    self.done()
                return
            self.step(self.easing(p))
        except Exception:
            app_log.log.exception("动画回调异常")
            self.cancelled = True
            return
        try:
            self.job = self.w.after(FRAME_MS, self._tick)
        except Exception:
            self.cancelled = True

    def cancel(self):
        self.cancelled = True
        if self.job is not None:
            try:
                self.w.after_cancel(self.job)
            except Exception as _e:
                app_log.log.warning('animations.py: 忽略异常 %s', _e)
            self.job = None


def animate(widget, duration, step, easing=STANDARD, done=None, key=None):
    store = widget.__dict__.setdefault("_anim_keys", {})
    if key:
        old = store.get(key)
        if old:
            old.cancel()
    a = _Anim(widget, duration, step, easing, done)
    if key:
        store[key] = a
    return a.start()


def fade_in(win, duration=260):
    try:
        win.attributes("-alpha", 0.0)
    except Exception:
        return
    animate(win, duration, lambda e: win.attributes("-alpha", e), STANDARD,
            done=lambda: win.attributes("-alpha", 1.0), key="fade")


def count_up(widget, setter, to, start=0, duration=620):
    to, start = int(to), int(start)
    if to == start:
        setter(to)
        return
    animate(widget, duration, lambda e: setter(int(round(start + (to - start) * e))),
            STANDARD, done=lambda: setter(to), key="count")


class Pulse:

    def __init__(self, widget, apply, period=2200):
        self.w, self.apply, self.period = widget, apply, period / 1000.0
        self.t0 = time.perf_counter()
        self.job = None
        self.stopped = False
        self._tick()

    def _tick(self):
        if self.stopped:
            return
        try:
            if not self.w.winfo_exists():
                return
            ph = ((time.perf_counter() - self.t0) % self.period) / self.period
            self.apply((1 - math.cos(ph * 2 * math.pi)) / 2)
        except Exception:
            return
        self.job = self.w.after(40, self._tick)

    def stop(self):
        self.stopped = True
        if self.job is not None:
            try:
                self.w.after_cancel(self.job)
            except Exception as _e:
                app_log.log.warning('animations.py: 忽略异常 %s', _e)
class SmoothScroll:

    def __init__(self, canvas, get_total, on_change):
        self.canvas = canvas
        self.get_total = get_total
        self.on_change = on_change
        self.target = None
        self.job = None
        self.last = 0.0

    def cancel(self):
        self.target = None
        if self.job is not None:
            try:
                self.canvas.after_cancel(self.job)
            except Exception as _e:
                app_log.log.warning('animations.py: 忽略异常 %s', _e)
            self.job = None

    def wheel(self, dy):
        total = max(1, self.get_total())
        view = self.canvas.winfo_height() or 1
        limit = max(0, total - view)
        base = self.target if self.target is not None else self.canvas.canvasy(0)
        self.target = max(0.0, min(float(limit), base + dy))
        if self.job is None:
            self.last = time.perf_counter()
            self._tick()

    def _tick(self):
        self.job = None
        if self.target is None:
            return
        total = max(1, self.get_total())
        cur = self.canvas.canvasy(0)
        now = time.perf_counter()
        dt = min(0.05, now - self.last)
        self.last = now
        diff = self.target - cur
        if abs(diff) < 0.6:
            nxt, done = self.target, True
        else:
            nxt, done = cur + diff * (1 - math.pow(0.0006, dt)), False
        self.canvas.yview_moveto(nxt / total)
        self.on_change()
        if done:
            self.target = None
            return
        self.job = self.canvas.after(FRAME_MS, self._tick)
