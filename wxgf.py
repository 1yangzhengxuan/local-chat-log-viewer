# -*- coding: utf-8 -*-
"""WXGF / WXAM 图片解码：从 VPS 起始码提取 HEVC，用 ffmpeg 转首帧 JPG。

参考资料：GitHub 上 chatlog / Wechat-Emoticon-Parser 对 WXAM 容器的解析结论：
wxgf 容器头部之后是 HEVC 裸流，真正可被 ffmpeg 识别的起点是 VPS NALU
`00 00 00 01 40 01`，而不是文件中第一个起始码。
"""
import os
import shutil
import subprocess
import tempfile
import threading
from PIL import Image

_LOCK = threading.Lock()
_CACHE = {}


def hevc_offset(data):
    """返回 HEVC VPS 起始码位置；找不到时退回首个 NALU 起始码。"""
    idx = data.find(b"\x00\x00\x00\x01\x40\x01")
    if idx >= 0:
        return idx
    return data.find(b"\x00\x00\x00\x01")


def _ffmpeg_exe():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def resolved(path):
    """若已有转换结果则返回 jpg 路径，否则返回空串；不会触发转换。"""
    if not path:
        return ""
    if os.path.splitext(path)[1].lower() != ".wxgf":
        return path if os.path.isfile(path) else ""
    out = os.path.splitext(path)[0] + ".jpg"
    return out if os.path.isfile(out) else ""


def to_jpeg(path):
    """把 .wxgf 转为同目录 .jpg；已存在则直接返回。失败返回空串。"""
    if not path:
        return ""
    if os.path.splitext(path)[1].lower() != ".wxgf":
        return path if os.path.isfile(path) else ""
    if path in _CACHE:
        return _CACHE[path]
    hit = resolved(path)
    if hit:
        _CACHE[path] = hit
        return hit
    if not os.path.isfile(path):
        _CACHE[path] = ""
        return ""

    exe = _ffmpeg_exe()
    if not exe:
        _CACHE[path] = ""
        return ""

    with _LOCK:
        hit = resolved(path)
        if hit:
            _CACHE[path] = hit
            return hit
        try:
            data = open(path, "rb").read()
            idx = hevc_offset(data)
            if idx < 0:
                _CACHE[path] = ""
                return ""
            out = os.path.splitext(path)[0] + ".jpg"
            with tempfile.TemporaryDirectory() as td:
                src = os.path.join(td, "in.hevc")
                dst = os.path.join(td, "out.jpg")
                with open(src, "wb") as f:
                    f.write(data[idx:])
                r = subprocess.run(
                    [exe, "-y", "-v", "error", "-f", "hevc", "-i", src,
                     "-frames:v", "1", dst],
                    capture_output=True, timeout=25,
                )
                if r.returncode != 0 or not os.path.isfile(dst):
                    _CACHE[path] = ""
                    return ""
                with Image.open(dst) as im:
                    im.verify()
                shutil.copyfile(dst, out)
            _CACHE[path] = out
            return out
        except Exception:
            _CACHE[path] = ""
            return ""
