
from __future__ import annotations

import ctypes
import glob
import hashlib
import json
import os
import re
import struct
import tempfile
import time
from typing import List, Optional, Tuple
from wechatauto.logger import wxlog

V1_MAGIC = b"\x07\x08\x05\x56\x02\x05"
V2_MAGIC = b"\x07\x08\x56\x32\x08\x07"
V1_HEADER_SZ = 22  
AES16_RE = re.compile(rb"[0-9a-zA-Z]{16,32}")
DEFAULT_SAVE_PATH = os.path.join(os.path.expanduser("~"), "Documents", "wechatauto_media")


def _jpeg_like(pt: bytes) -> bool:
    return (
        (pt[:3] == b"\xff\xd8\xff")
        or pt[:4] in (b"\x89PNG", b"GIF8", b"RIFF")
        or pt[:4] == b"wxgf"  
    )


def aligned_aes_block_size(aes_size: int) -> int:
    return aes_size + (16 - aes_size % 16) if aes_size % 16 else aes_size + 16


_FOOTER_MAX = 32

_IMG_END_MARK = (
    (b"\xff\xd8", b"\xff\xd9"),
    (b"\x89PNG\r\n\x1a\n", b"\x49\x45\x4e\x44\xae\x42\x60\x82"),
)


def strip_container_footer(plain: bytes) -> Tuple[bytes, int]:
    for soi, end in _IMG_END_MARK:
        if not plain.startswith(soi) or len(plain) <= len(end):
            continue
        if plain.endswith(end):
            return plain, 0
        i = plain.rfind(end)
        if i > 0 and len(plain) - i - len(end) <= _FOOTER_MAX:
            return plain[:i + len(end)], len(plain) - i - len(end)
    return plain, 0


class MediaDownloader:

    def __init__(self, db, save_dir: Optional[str] = None,
                 image_key: Optional[str] = None,
                 cfg_dword: Optional[int] = None):
        self.db = db
        self.save_dir = save_dir or DEFAULT_SAVE_PATH
        self._image_key = image_key  
        self._cfg_dword = cfg_dword  
        self._xor_key: Optional[int] = None
        self._img_key: Optional[Tuple[str, int]] = None
        self._key_probe: Optional[bytes] = None

    @staticmethod
    def derive_image_keys(cfg_dword: int, wxid: str) -> Tuple[str, int]:
        xor_key = cfg_dword & 0xFF
        aes_key = hashlib.md5(
            ("%d" % cfg_dword + wxid).encode("utf-8")).hexdigest()[:16]
        return aes_key, xor_key

    def _derive_cfg_key(self) -> Optional[Tuple[str, int]]:
        cfg_dword = self._cfg_dword
        if cfg_dword is None:
            cfg_dword = getattr(self.db, "cfg_dword", None)
        if not cfg_dword:
            return None
        aes_key, xor_key = self.derive_image_keys(cfg_dword, self.db.wxid)
        if self._validate_key(aes_key):
            return aes_key, xor_key
        return None

    def _probe_ct(self, dat_path: Optional[str] = None) -> bytes:
        if self._key_probe is not None:
            return self._key_probe
        if dat_path is None:
            base = os.path.join(self.db.account_dir, "msg", "attach")
            hits = glob.glob(os.path.join(base, "*", "*", "Img", "*.dat"))
            if not hits:
                return b""
            dat_path = hits[0]
        with open(dat_path, "rb") as f:
            head = f.read(32)
        if head[:6] == V2_MAGIC:
            self._key_probe = head[15:31]
        else:
            self._key_probe = head[V1_HEADER_SZ: V1_HEADER_SZ + 16]
        return self._key_probe

    def _validate_key(self, aes_key: str) -> bool:
        probe = self._probe_ct()
        if not probe:
            return False
        try:
            from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
            dec = Cipher(algorithms.AES(aes_key.encode()), modes.ECB()).decryptor()
            return _jpeg_like(dec.update(probe) + dec.finalize())
        except Exception:
            return False

    def _key_store(self) -> str:
        return os.path.join(self.db.workdir, "image_keys.json")

    def _load_persisted_key(self) -> Optional[str]:
        try:
            with open(self._key_store(), "r", encoding="utf-8") as f:
                saved = json.load(f)
            key = saved.get(self.db.account)
        except (OSError, ValueError, json.JSONDecodeError):
            return None
        if key and self._validate_key(key):
            return key
        return None

    def _persist_key(self, aes_key: str) -> None:
        try:
            with open(self._key_store(), "r", encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError, json.JSONDecodeError):
            saved = {}
        saved[self.db.account] = aes_key
        try:
            os.makedirs(os.path.dirname(self._key_store()), exist_ok=True)
            with open(self._key_store(), "w", encoding="utf-8") as f:
                json.dump(saved, f, indent=2)
        except OSError:
            pass

    def _collect_templates(self, limit: int = 32, keep: int = 16) -> List[str]:
        base = os.path.join(self.db.account_dir, "msg", "attach")
        hits = glob.glob(os.path.join(base, "*", "*", "Img", "*_t.dat"))
        hits.sort(key=os.path.getmtime, reverse=True)
        return hits[:keep]

    def _get_xor_key(self, templates: List[str]) -> Optional[int]:
        tails: Dict[Tuple[int, int], int] = {}
        for p in templates:
            try:
                with open(p, "rb") as f:
                    f.seek(-2, 2)
                    tail = f.read(2)
            except OSError:
                continue
            if len(tail) == 2:
                tails[(tail[0], tail[1])] = tails.get((tail[0], tail[1]), 0) + 1
        for (x, y), _ in sorted(tails.items(), key=lambda kv: -kv[1]):
            key = x ^ 0xFF
            if y ^ 0xD9 == key:
                return key
        return None

    def _derive_xor_key(self, dat_path: str) -> int:
        for cand in (
            dat_path[:-4] + "_t.dat",
            dat_path[:-4] + "_h.dat",
            dat_path,
        ):
            if not os.path.exists(cand):
                continue
            try:
                with open(cand, "rb") as f:
                    f.seek(0, 2)
                    back = min(f.tell(), 2 + _FOOTER_MAX)
                    f.seek(-back, 2)
                    tail = f.read()
            except OSError:
                continue
            for off in range(len(tail) - 1):
                key = tail[-2 - off] ^ 0xFF
                if tail[-1 - off] ^ key == 0xD9:
                    return key

        return 0x88

    def _install_xor_key(self) -> int:
        if self._xor_key is not None:
            return self._xor_key
        derived = self._derive_cfg_key()
        if derived:
            self._xor_key = derived[1]
        else:
            self._xor_key = self._get_xor_key(self._collect_templates())
        if self._xor_key is None:
            self._xor_key = 0x88
        return self._xor_key

    def _scan_aes_key(self, monitor: bool = False,
                      monitor_timeout: float = 120.0) -> Optional[str]:
        probe = self._probe_ct()
        if not probe:
            return None
        pids = self.db._find_weixin_pids()
        if not pids:
            return None
        from . import db as _dbmod
        k32 = _dbmod._k32
        MBI = _dbmod._MBI

        ASCII32_RE = re.compile(rb"[^a-zA-Z0-9]([a-zA-Z0-9]{32})[^a-zA-Z0-9]")
        U16_RE = re.compile(rb"(?:[a-zA-Z0-9]\x00){32}")

        def read_mem(h, addr: int, n: int):
            buf = ctypes.create_string_buffer(n)
            br = ctypes.c_size_t(0)
            if k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, n, ctypes.byref(br)) and br.value:
                return buf.raw[: br.value]
            return None

        def _try_key(key16: bytes) -> bool:
            try:
                from cryptography.hazmat.primitives.ciphers import (
                    Cipher, algorithms, modes,
                )
                pt = Cipher(algorithms.AES(key16), modes.ECB()).decryptor()
                out = pt.update(probe) + pt.finalize()
            except Exception as exc:
                wxlog.debug(f'图片密钥试解失败：{exc!r}')
                return False
            return out[:3] == b"\xff\xd8\xff" or _jpeg_like(out)

        def _candidates(buf: bytes):
            for m in ASCII32_RE.finditer(buf):
                yield m.group(1)[:16].encode() if isinstance(m.group(1), str) else m.group(1)[:16]
            for m in U16_RE.finditer(buf):
                yield bytes(b for i, b in enumerate(m.group()) if i % 2 == 0)[:16]

        def _scan_once() -> Optional[str]:
            for pid in pids:
                h = k32.OpenProcess(0x0010 | 0x0400, False, pid)
                if not h:
                    continue
                try:
                    addr = 0
                    while True:
                        mbi = MBI()
                        r = k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
                        if r == 0:
                            break
                        if (
                            mbi.State == 0x1000
                            and (mbi.Protect & 0xFF) & 0xE6
                            and not (mbi.Protect & 0x100)
                            and 0 < mbi.RegionSize < 0x2000000
                        ):
                            buf = read_mem(h, mbi.BaseAddress or 0, mbi.RegionSize)
                            if buf:
                                for key in _candidates(buf):
                                    if _try_key(key):
                                        return key.decode("ascii", "replace")
                        addr = (mbi.BaseAddress or 0) + mbi.RegionSize
                finally:
                    k32.CloseHandle(h)
            return None

        found = _scan_once()
        if found or not monitor:
            return found

        print(
            "未在微信进程内存中找到图片 AES 密钥。\n"
            "请现在打开微信，进入任意聊天，点击一张图片查看大图，\n"
            f"本程序将在 {monitor_timeout:.0f} 秒内自动捕获密钥..."
        )
        start = time.time()
        while time.time() - start < monitor_timeout:
            time.sleep(2.0)
            found = _scan_once()
            if found:
                return found
        return None

    def detect_image_key(self, refresh: bool = False) -> Optional[Tuple[str, int]]:
        if self._img_key and not refresh:
            return self._img_key
        probe = self._probe_ct()
        if not probe:
            return None
        templates = self._collect_templates()
        xor_key = self._get_xor_key(templates)
        if xor_key is None:
            dat = self._dbg_last_dat()
            xor_key = self._derive_xor_key(dat) if dat else 0x88
        derived = self._derive_cfg_key()
        if derived:
            self._xor_key = xor_key = derived[1]
            self._img_key = (derived[0], derived[1])
            return self._img_key
        aes_key = None
        if self._image_key and self._validate_key(self._image_key):
            aes_key = self._image_key
        if not aes_key:
            aes_key = self._load_persisted_key()
        if not aes_key:
            aes_key = self._scan_aes_key(monitor=True)
            if aes_key:
                self._persist_key(aes_key)
        if not aes_key:
            return None
        self._img_key = (aes_key, xor_key)
        return self._img_key

    def decrypt_image(self, dat_path: str, aes_key: Optional[str] = None,
                      xor_key: Optional[int] = None) -> bytes:
        with open(dat_path, "rb") as f:
            data = f.read()
        if not data:
            raise ValueError("空文件: %s" % dat_path)
        magic = data[:6]
        if magic == V2_MAGIC:
            return self._decrypt_v2(data, dat_path, aes_key, xor_key)
        if magic == V1_MAGIC:
            if xor_key is None:
                xor_key = self._derive_xor_key(dat_path)
            key = data[6:22]
            body = data[22:]
            return bytes(b ^ (xor_key & 0xFF) for b in body)
        for cand in (0x88, 0x30, 0xFF, 0xE9):
            out = bytes(b ^ cand for b in data)
            if out[:3] == b"\xff\xd8\xff" or out[:4] == b"\x89PNG":
                return out
        raise ValueError("无法识别的图片加密格式: %s" % dat_path)

    def _resolve_aes_key(self) -> Optional[str]:
        if self._image_key and self._validate_key(self._image_key):
            return self._image_key
        derived = self._derive_cfg_key()
        if derived:
            return derived[0]
        cached = self._load_persisted_key()
        if cached:
            return cached
        key = self._scan_aes_key(monitor=True)
        if key:
            self._persist_key(key)
        return key

    def _decrypt_v2(self, data: bytes, dat_path: str,
                    aes_key: Optional[str], xor_key: Optional[int]) -> bytes:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        aes_size, xor_size = struct.unpack_from("<LL", data, 6)
        if xor_key is None:
            xor_key = self._install_xor_key()
        if aes_key is None:
            aes_key = self._resolve_aes_key()
            if not aes_key:
                raise RuntimeError(
                    "无法获取图片 AES 密钥：请保持微信登录，并先在微信聊天中"
                    "打开（点击查看大图）任意一张图片，再重试 detect_image_key()；"
                    "或通过 MediaDownloader(image_key='...') 手动传入密钥。"
                )
        aes_blk = aligned_aes_block_size(aes_size)
        off = 15
        aes_data = data[off: off + aes_blk]
        off += aes_blk
        raw_data = data[off: len(data) - xor_size]
        xor_data = data[len(data) - xor_size:]
        dec = Cipher(algorithms.AES(aes_key.encode()), modes.ECB()).decryptor()
        pt = dec.update(aes_data) + dec.finalize()
        pad = pt[-1] if pt else 0
        if 1 <= pad <= 16 and all(b == pad for b in pt[-pad:]):
            pt = pt[:-pad]
        out = pt + raw_data + bytes(b ^ (xor_key & 0xFF) for b in xor_data)
        out, footer = strip_container_footer(out)
        if footer:
            wxlog.debug("V2 尾部 %d 字节页脚已按结束标记裁剪: %s"
                        % (footer, dat_path))
        return out

    def _chat_md5(self, user: str) -> str:
        import hashlib
        return hashlib.md5(user.encode()).hexdigest()

    def _month_of(self, create_time: int) -> str:
        return time.strftime("%Y-%m", time.localtime(create_time))

    def _find_dat(self, user: str, md5: str, create_time: int,
                  thumbnail: bool = False) -> Optional[str]:
        base = os.path.join(self.db.account_dir, "msg", "attach", self._chat_md5(user))
        target = md5 + ("_t.dat" if thumbnail else ".dat")
        for root, _, files in os.walk(base):
            for f in files:
                if f == target:
                    return os.path.join(root, f)
        return None

    IMAGE_TIERS = ("original", "mid", "thumb")

    ZOOM_REQUEST = "图片原始大小"
    ZOOM_SHOWN = "图片适应窗口大小"

    def _image_files(self, user: str, md5: str) -> dict:
        want = {md5 + "_h.dat": "original", md5 + ".dat": "mid",
                md5 + "_t.dat": "thumb"}
        base = os.path.join(self.db.account_dir, "msg", "attach", self._chat_md5(user))
        out = {}
        for root, _, files in os.walk(base):
            for f in files:
                tier = want.get(f)
                if tier and tier not in out:
                    p = os.path.join(root, f)
                    try:
                        out[tier] = (p, os.path.getsize(p))
                    except OSError:
                        continue
        return out

    @staticmethod
    def original_ready(h_size: Optional[int], mid_size: Optional[int] = None,
                       min_bytes: int = 1024) -> bool:
        return bool(h_size) and int(h_size) >= int(min_bytes)

    @staticmethod
    def _image_complete(data) -> bool:
        if not data or len(data) < 16:
            return False
        head = data[:8]
        if head[:3] == b"\xff\xd8\xff":          
            return b"\xff\xd9" in data[-64:]
        if head[:4] == b"\x89PNG":               
            return b"IEND" in data[-16:]
        if head[:6] in (b"GIF87a", b"GIF89a"):   
            return b"\x3b" in data[-16:]
        return True

    def _wait_tier(self, user: str, md5: str, min_bytes: int = 1024,
                   until: Optional[float] = None, tiers=("original",)):
        last = {}
        while True:
            files = self._image_files(user, md5)
            expired = until is not None and time.time() >= until
            for t in tiers:                      
                hit = files.get(t)
                if not hit or not self.original_ready(hit[1], min_bytes=min_bytes):
                    continue
                if last.get(t) == hit[1] or expired:
                    return (t, hit[0], hit[1])
                last[t] = hit[1]
            if expired:
                return None
            time.sleep(0.5)

    def _newer_image_count(self, user: str, sort_seq) -> int:
        if sort_seq is None:
            return 0
        try:
            rows = self.db.get_image_rows(user, limit=400)
        except Exception:
            return 0
        return sum(1 for r in rows if (r.get('sort_seq') or 0) > sort_seq)

    @staticmethod
    def _order_bubbles(pairs, n_newer: int) -> list:
        ordered = sorted(pairs, key=lambda p: p[1])
        if not ordered:
            return []
        idx = len(ordered) - 1 - max(0, int(n_newer))
        if idx < 0 or idx >= len(ordered):
            return [ch for ch, _ in ordered]
        chosen = ordered.pop(idx)
        return [chosen[0]] + [ch for ch, _ in ordered]

    _UI_ROW_KIND = {"mmui::ChatBubbleReferItemView": "image",
                    "mmui::ChatTextItemView": "text"}
    _DB_ROW_KIND = {"图片": "image", "文本": "text"}

    def _visible_rows(self, lst) -> list:
        out = []
        try:
            children = lst.GetChildren()
            lr = lst.BoundingRectangle
        except Exception as e:
            wxlog.debug("读消息列表子节点失败：%s", e)
            return out
        for ch in children:
            try:
                kind = self._UI_ROW_KIND.get(ch.ClassName or "")
                if kind is None:
                    continue
                if kind == "image" and (ch.Name or "") != "图片":
                    continue      
                r = ch.BoundingRectangle
                cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
                if not (lr.left <= cx <= lr.right and lr.top <= cy <= lr.bottom):
                    wxlog.debug("%s行矩形在列表外（未渲染）：(%d,%d,%d,%d)",
                                kind, r.left, r.top, r.right, r.bottom)
                    continue
                out.append((kind, ch.Name or "", ch))
            except Exception as e:
                wxlog.debug("读列表子节点失败：%s", e)
                continue
        return out

    @staticmethod
    def _same_text(a: str, b: str) -> bool:
        a, b = (a or "").strip(), (b or "").strip()
        if not a or not b:
            return False
        return a == b or a[:10] in b or b[:10] in a

    def _align_window(self, ui, db, min_score: float = 0.6, min_text_anchors: int = 2):
        n, m = len(ui), len(db)
        if not n or m < n:
            return None
        scored = []
        for o in range(0, m - n + 1):
            hit = anchors = 0
            for i in range(n):
                kind, name, _c = ui[i]
                d = db[o + i]
                if d["kind"] != kind:
                    continue
                if kind == "text":
                    if not self._same_text(name, d.get("content") or ""):
                        continue
                    anchors += 1
                hit += 1
            scored.append((hit / float(n), anchors, o))
        scored.sort(key=lambda t: (-t[0], -t[1], t[2]))
        best_score, best_anchors, best_off = scored[0]
        if best_score < float(min_score) or best_anchors < int(min_text_anchors):
            return None
        ties = [o for sc, an, o in scored
                if sc >= best_score - 1e-9 and an >= best_anchors]
        return {"offset": best_off, "score": best_score,
                "anchors": best_anchors, "ties": sorted(ties)}

    def _align_index(self, ui, db, target_local_id, min_score: float = 0.6,
                     min_text_anchors: int = 2):
        w = self._align_window(ui, db, min_score, min_text_anchors)
        if not w:
            return None
        try:
            ti = next(i for i, d in enumerate(db)
                      if d.get("local_id") == target_local_id)
        except StopIteration:
            return None
        idx = None
        for o in w["ties"]:
            j = ti - o
            if not (0 <= j < len(ui)) or ui[j][0] != "image":
                return None          
            if idx is None:
                idx = j
            elif idx != j:
                return None          
        return idx

    @staticmethod
    def _plan_scroll(delta_rows: int, rows_per_notch: float = 1.0, max_notches: int = 12):
        if not delta_rows:
            return (0, 0)
        per = max(0.2, float(rows_per_notch))
        notches = min(int(max_notches), max(1, int(abs(int(delta_rows)) / per + 0.999)))
        return (-120 if delta_rows > 0 else 120, notches)

    BUBBLE_ANCHOR_PX = 300

    @classmethod
    def _bubble_click_xs(cls, rect, is_self) -> list:
        w = int(rect.right) - int(rect.left)
        pct = int(w * 0.12)
        anchor = min(max(cls.BUBBLE_ANCHOR_PX, pct), int(w * 0.45))
        if is_self:
            cands = [int(rect.right) - anchor, int(rect.right) - pct,
                     int(rect.left) + anchor, int(rect.left) + pct]
        else:
            cands = [int(rect.left) + anchor, int(rect.left) + pct,
                     int(rect.right) - anchor, int(rect.right) - pct]
        xs = []
        for x in cands:
            if x not in xs:
                xs.append(x)
        return xs

    def _sent_by_self(self, row) -> bool:
        sid = row.get("sender_id")
        if sid is None:
            sid = row.get("real_sender_id")
        try:
            sid = int(sid)
        except (TypeError, ValueError):
            return False
        own = ""
        try:
            own = (getattr(self.db, "wxid", "") or "").strip()
        except Exception:
            own = ""
        who = str(row.get("sender_username") or "").strip()
        if not who:
            try:
                who = self.db.sender_username(row.get("shard") or "", sid)
            except Exception:
                who = ""
        if own and who:
            return who == own
        wxlog.debug("发送者解析不出来（shard=%s sid=%s），按非本机发送处理",
                    row.get("shard"), sid)
        return False

    _PREVIEW_TITLES = ("图片和视频",)

    @staticmethod
    def _preview_windows():
        try:
            import uiautomation as auto
        except ImportError:
            return []
        out = []
        try:
            tops = auto.GetRootControl().GetChildren()
        except Exception:
            return out
        for w in tops:
            cls = w.ClassName or ""
            inner = None
            if "PreviewWindow" in cls:
                inner = w
            elif (w.Name or "").strip() in MediaDownloader._PREVIEW_TITLES \
                    and cls.startswith("Qt"):
                try:
                    kids = w.GetChildren()
                except Exception:
                    kids = []
                inner = next((k for k in kids
                              if "PreviewWindow" in (k.ClassName or "")), w)
            if inner is None:
                continue
            try:
                h = w.NativeWindowHandle or id(w)
            except Exception:
                h = id(w)
            out.append((h, inner))
        return out

    def _write_decrypted(self, data: bytes, stem: str, save_dir: Optional[str]) -> str:
        if data[:3] == b"\xff\xd8\xff":
            ext = "jpg"
        elif data[:4] == b"\x89PNG":
            ext = "png"
        elif data[:3] == b"GIF":
            ext = "gif"
        elif data[:4] == b"wxgf":
            jpg = self._wxgf_to_jpg(data)
            if jpg is not None:
                out = self._out(save_dir, stem + ".jpg")
                with open(out, "wb") as f:
                    f.write(jpg)
                return out
            ext = "wxgf"
        else:
            ext = "img"
        out = self._out(save_dir, stem + "." + ext)
        with open(out, "wb") as f:
            f.write(data)
        return out

    def image_status(self, user: str, local_id: int, verify: bool = False,
                     shard: Optional[str] = None) -> dict:
        row = self.db.get_message_row(user, local_id, local_type=3, shard=shard)
        if not row or row.get("local_type") != 3:
            return {"local_id": local_id, "md5": None, "tiers": {},
                    "best": None, "available": False, "reason": "no_message_row"}
        md5 = self._img_md5(row)
        if not md5:
            return {"local_id": local_id, "md5": None, "tiers": {},
                    "best": None, "available": False, "reason": "no_md5"}
        return self._image_status_for(user, local_id, md5, verify=verify)

    def _image_status_for(self, user: str, local_id: int, md5: str,
                          verify: bool = False) -> dict:
        files = self._image_files(user, md5)
        tiers = {t: sz for t, (_p, sz) in files.items()}
        best = next((t for t in self.IMAGE_TIERS if t in tiers), None)
        reason = "no_local_copy"
        if "original" in tiers:
            ok = self.original_ready(tiers["original"])
            if ok and verify:
                complete = self._decrypted_complete(user, md5)
                if complete is False:
                    ok = False
            reason = "ok" if ok else "original_partial"
            if not ok:
                best = next((t for t in ("mid", "thumb") if t in tiers), None)
        elif "mid" in tiers:
            reason = "mid_only"
        elif "thumb" in tiers:
            reason = "only_thumbnail"
        return {"local_id": local_id, "md5": md5, "tiers": tiers,
                "best": best, "available": reason == "ok", "reason": reason,
                "has_mid": ("mid" in tiers) or ("original" in tiers)}

    def _decrypted_complete(self, user: str, md5: str):
        path = (self._image_files(user, md5).get("original") or (None, 0))[0]
        if not path:
            return None
        try:
            data = self.decrypt_image(path)
        except Exception:
            return None
        if not data:
            return None
        return self._image_complete(data)

    def list_image_status(self, user: str, limit: int = 300) -> List[dict]:
        rows = self.db.get_image_rows(user, limit=max(1, int(limit)))
        out = []
        cache = {}
        for r in rows:
            md5 = self._img_md5(r)
            if not md5:
                out.append({"local_id": r.get("local_id"), "md5": None, "tiers": {},
                            "best": None, "available": False, "reason": "no_md5",
                            "shard": r.get("shard")})
                continue
            st = cache.get(md5)
            if st is None:
                st = self._image_status_for(user, r.get("local_id"), md5)
                cache[md5] = st
            out.append(dict(st, local_id=r.get("local_id"),
                            create_time=r.get("create_time"),
                            shard=r.get("shard")))
        return out

    def _out(self, save_dir: Optional[str], name: str) -> str:
        d = save_dir or self.save_dir
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, name)

    def _extract_hevc(self, data: bytes) -> Optional[bytes]:
        start = data.find(b"\x00\x00\x00\x01")
        return data[start:] if start >= 0 else None

    @staticmethod
    def _ffmpeg_exe() -> Optional[str]:
        import shutil
        exe = shutil.which("ffmpeg")
        if exe:
            return exe
        try:
            import imageio_ffmpeg
            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            return None

    def _wxgf_to_jpg(self, data: bytes) -> Optional[bytes]:
        exe = self._ffmpeg_exe()
        if exe is None:
            return None
        hevc = self._extract_hevc(data)
        if not hevc:
            return None
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "in.hevc")
            dst = os.path.join(td, "out.jpg")
            with open(src, "wb") as f:
                f.write(hevc)
            try:
                r = subprocess.run(
                    [exe, "-y", "-v", "error", "-i", src, "-frames:v", "1", dst],
                    capture_output=True, timeout=30,
                )
            except Exception:
                return None
            if r.returncode == 0:
                try:
                    with open(dst, "rb") as f:
                        out = f.read()
                    return out if out[:3] == b"\xff\xd8\xff" else None
                except OSError:
                    return None
        return None

    def _img_md5(self, row: dict) -> Optional[str]:
        pi = row.get("packed_info")
        content = row.get("content")
        for blob in (pi, content):
            if isinstance(blob, bytes):
                m = re.search(rb"([0-9a-fA-F]{32})", blob)
                if m:
                    return m.group(1).decode().lower()
        return None

    @staticmethod
    def _pick_full(files, mid_sz):
        hit = files.get('original')
        if hit and MediaDownloader.original_ready(hit[1], mid_sz):
            return hit, '_h'
        if 'mid' in files:
            return files['mid'], ''
        return None

    def download_image(self, user: str, local_id: int, save_dir: Optional[str] = None,
                       aes_key: Optional[str] = None, xor_key: Optional[int] = None,
                       tier: Optional[str] = None,
                       shard: Optional[str] = None) -> Optional[str]:
        row = self.db.get_message_row(user, local_id, local_type=3, shard=shard)
        if not row or row["local_type"] != 3:
            return None
        md5 = self._img_md5(row)
        if not md5:
            return None
        files = self._image_files(user, md5)
        if not files:
            return None
        mid_sz = (files.get('mid') or (0, 0))[1]
        if tier is None:                       
            if 'mid' in files:
                pick, suffix = files['mid'], ''
            elif 'thumb' in files:
                pick, suffix = files['thumb'], '_thumb'
            else:
                return None
        elif tier == 'original':
            hit = files.get('original')
            if not hit or not self.original_ready(hit[1], mid_sz):
                return None
            pick, suffix = hit, '_h'
        elif tier == 'best':
            hit = files.get('original')
            if hit and self.original_ready(hit[1], mid_sz):
                pick, suffix = hit, '_h'
            elif 'mid' in files:
                pick, suffix = files['mid'], ''
            elif 'thumb' in files:
                pick, suffix = files['thumb'], '_thumb'
            else:
                return None
        elif tier == 'full':
            got = self._pick_full(files, mid_sz)
            if got is None:
                wxlog.debug("图片 %s/%s 本机只有预览图（或压根没下过）：download_image 不碰"
                            "界面，要让微信去下请用 download_image_original()", user, local_id)
                return None
            pick, suffix = got
        elif tier in ('mid', 'thumb'):
            hit = files.get(tier)
            if not hit:
                return None
            pick, suffix = hit, ('' if tier == 'mid' else '_thumb')
        else:
            return None
        data = self.decrypt_image(pick[0], aes_key, xor_key)
        return self._write_decrypted(data, "%s_%s%s" % (user, local_id, suffix), save_dir)

    @staticmethod
    def _scroll_list(lst, delta: int, times: int, uia, hwnd, pid) -> bool:
        from .moment import _send_scroll
        r = lst.BoundingRectangle
        x = int((r.left + r.right) / 2)
        y = int((r.top + r.bottom) / 2)
        if hwnd:
            try:
                uia._force_foreground(hwnd)
            except Exception as e:
                wxlog.debug("置前台失败：%s", type(e).__name__)
        return bool(_send_scroll(x, y, delta=delta, times=int(times), expect_pid=pid))

    def _locate_image_row(self, local_id, lst, db_seq, uia, hwnd, pid,
                          deadline, max_scrolls: int = 6):
        rows_per_notch = 1.0
        last = None                       
        for attempt in range(int(max_scrolls) + 1):
            if time.time() >= deadline:
                return None, "align"
            ui = self._visible_rows(lst)
            w = self._align_window(ui, db_seq)
            if not w:
                return None, "align"
            try:
                ti = next(i for i, d in enumerate(db_seq)
                          if d.get("local_id") == local_id)
            except StopIteration:
                return None, "not-in-db"
            idx = self._align_index(ui, db_seq, local_id)
            if idx is not None:
                return ui[idx][2], ("aligned" if attempt == 0 else "aligned-after-%d" % attempt)
            if last is not None:
                if w["offset"] == last[0]:
                    return None, "scroll-stuck"
                rows_per_notch = max(0.2, abs(w["offset"] - last[0]) / float(max(1, last[1])))
                last = None
                wxlog.debug("实测每格滚 %.1f 行", rows_per_notch)
            if attempt >= int(max_scrolls):
                return None, "scroll-limit"
            o, n = w["offset"], len(ui)
            delta_rows = (ti - (o + n - 1)) if ti >= o + n else (ti - o)
            sign, notches = self._plan_scroll(delta_rows, rows_per_notch)
            if not notches:
                return None, "align"
            wxlog.debug("目标在可视窗口%s %d 行处，滚 %d 格（每格≈%.1f 行）",
                        "之后（更新）" if delta_rows > 0 else "之前（更早）",
                        abs(delta_rows), notches, rows_per_notch)
            if not self._scroll_list(lst, sign, notches, uia, hwnd, pid):
                return None, "scroll-blocked"
            last = (o, notches)
            time.sleep(0.9)
        return None, "scroll-limit"

    _SAVE_EXT = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")

    def _recent_images(self, root, since):
        out = {}
        stack = [root]
        while stack:
            d = stack.pop()
            try:
                entries = list(os.scandir(d))
            except OSError:
                continue
            for e in entries:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if e.stat(follow_symlinks=False).st_mtime >= since:
                            stack.append(e.path)
                    elif e.name.lower().endswith(self._SAVE_EXT):
                        st = e.stat()
                        if st.st_mtime >= since:
                            out[e.path] = (st.st_mtime, st.st_size)
                except OSError:
                    continue
        return out

    @staticmethod
    def _new_images(before, after):
        return [p for p, (mt, sz) in after.items()
                if p not in before or before[p][0] < mt - 1e-6]

    @staticmethod
    def _find_by_name(ctrl, pred, max_depth=14, _d=0):
        if _d > max_depth:
            return None
        for k in ctrl.GetChildren():
            try:
                if pred((k.Name or "").strip()):
                    return k
            except Exception:
                continue
            got = MediaDownloader._find_by_name(k, pred, max_depth, _d + 1)
            if got is not None:
                return got
        return None

    @staticmethod
    def _save_dialog():
        try:
            import uiautomation as auto
        except ImportError:
            return None
        try:
            tops = auto.GetRootControl().GetChildren()
        except Exception:
            return None
        for w in tops:
            try:
                if (w.ClassName or "") != "#32770":
                    continue
                if MediaDownloader._find_button(
                        w, lambda n: n.startswith("保存")) is None:
                    continue
                return w
            except Exception:
                continue
        return None

    _BAD_EDIT_WORDS = ("类型", "格式", "搜索")

    @staticmethod
    def _find_button(ctrl, pred, max_depth=14, _d=0):
        if _d > max_depth:
            return None
        for k in ctrl.GetChildren():
            try:
                ctype = k.ControlTypeName or ""
                name = (k.Name or "").strip()
            except Exception:
                continue
            if "Button" in ctype and pred(name):
                return k
            got = MediaDownloader._find_button(k, pred, max_depth, _d + 1)
            if got is not None:
                return got
        return None

    @staticmethod
    def _dialog_button(dlg, names):
        return MediaDownloader._find_button(
            dlg, lambda n: any(n == x or n.startswith(x + "(") or n == x + "(S)"
                               for x in names))

    @staticmethod
    def _first_edit(root, max_depth=14):
        found = []

        def walk(c, d=0):
            if d > max_depth:
                return
            try:
                kids = list(c.GetChildren())
            except Exception:
                return
            for k in kids:
                try:
                    is_edit = "Edit" in (k.ControlTypeName or "")
                except Exception:
                    is_edit = False
                if is_edit:
                    found.append(k)
                walk(k, d + 1)

        walk(root)
        for e in found:
            try:
                blob = (e.Name or "") + " " + (e.ClassName or "")
            except Exception:
                blob = ""
            if any(w in blob for w in MediaDownloader._BAD_EDIT_WORDS):
                continue
            return e
        return None

    @staticmethod
    def _file_name_edit(dlg):
        hit = MediaDownloader._find_by_name(dlg, lambda n: "文件名" in n)
        if hit is not None:
            if "Edit" in (hit.ControlTypeName or ""):
                return hit
            inner = MediaDownloader._first_edit(hit)
            if inner is not None:
                return inner
        return MediaDownloader._first_edit(dlg)

    def _fill_save_dialog(self, dlg, target):
        edit = self._file_name_edit(dlg)
        btn = self._dialog_button(dlg, ("保存", "Save"))
        if edit is None or btn is None:
            return False
        try:
            edit.GetValuePattern().SetValue(target)
        except Exception:
            return False
        try:
            btn.GetInvokePattern().Invoke()
            return True
        except Exception:
            return False

    @staticmethod
    def _cancel_save_dialog(dlg):
        btn = MediaDownloader._dialog_button(dlg, ("取消", "Cancel"))
        if btn is None:
            return False
        try:
            btn.GetInvokePattern().Invoke()
            return True
        except Exception:
            return False

    @staticmethod
    def _looks_preview(size, ref_thumb=None, ref_mid=None):
        if not size:
            return False
        if ref_mid and size < 0.8 * float(ref_mid):
            return True
        if ref_thumb and not ref_mid and size <= 1.3 * float(ref_thumb):
            return True
        return False

    def _click_zoom_to_load(self, win):
        btn = self._find_preview_button(win, (self.ZOOM_REQUEST, self.ZOOM_SHOWN))
        if btn is None or (btn.Name or "").strip() != self.ZOOM_REQUEST:
            return False
        try:
            btn.Click()
        except Exception:
            try:
                btn.GetInvokePattern().Invoke()
            except Exception:
                return False
        return True

    def _save_via_button(self, win, save_dir, stem, deadline, t0,
                         ref_thumb=None, ref_mid=None, attempts=2):
        target = self._out(save_dir, stem + ".jpg")
        best = 0
        for n in range(1, max(1, int(attempts)) + 1):
            size = self._save_once(win, target, deadline, t0)
            if size is None:
                return self._restore_best(target, best)
            if size > best:
                best = size
                self._stash_best(target)
            if not self._looks_preview(size, ref_thumb, ref_mid):
                wxlog.info("已用预览窗「保存」拿到明文图：%s（%d KB）",
                           os.path.basename(target), size // 1024)
                return self._restore_best(target, best)
            if n < max(1, int(attempts)):
                wxlog.info("第 %d 次「保存」写出的还是预览图那份（%d KB，本机 .dat 是 %s KB），"
                           "点「图片原始大小」再存一次", n, size // 1024,
                           int(ref_mid) // 1024 if ref_mid else "?")
                self._click_zoom_to_load(win)
                time.sleep(1.5)
        wxlog.warning("点了 %d 次「保存」，写出来的仍是预览图那份（%d KB）——"
                      "这张在微信侧最多就是这个尺寸，要真原件只能让对方重发原图",
                      max(1, int(attempts)), best // 1024)
        return self._restore_best(target, best)

    @staticmethod
    def _stash_best(target):
        try:
            with open(target, "rb") as s:
                data = s.read()
            with open(target + ".best", "wb") as d:
                d.write(data)
        except OSError as e:
            wxlog.debug("留保存产物副本失败：%s", e)

    @staticmethod
    def _restore_best(target, best):
        keep = target + ".best"
        try:
            if best and os.path.isfile(keep) and (
                    not os.path.isfile(target) or os.path.getsize(target) < best):
                with open(keep, "rb") as s:
                    data = s.read()
                with open(target, "wb") as d:
                    d.write(data)
                wxlog.debug("后一遍「保存」写出的更小，换回最大的那份（%d KB）",
                            len(data) // 1024)
        except OSError as e:
            wxlog.debug("换回最大那份失败：%s", e)
        finally:
            try:
                if os.path.isfile(keep):
                    os.remove(keep)
            except OSError:
                pass
        return target if best else None

    def _save_once(self, win, target, deadline, t0):
        btn = self._find_preview_button(win, "保存")
        if btn is None:
            wxlog.debug("预览窗里没有「保存」按钮，保存兜底跳过")
            return None
        acc = getattr(self.db, "account_dir", None)
        home = os.path.expanduser("~")
        roots = [p for p in (acc, os.path.join(home, "Downloads"),
                             os.path.join(home, "Pictures"),
                             os.path.join(home, "Documents", "WeChat Files"))
                 if p and os.path.isdir(p)]
        since = max(t0 - 2.0, time.time() - 120.0)
        before = {}
        for r in roots:
            before.update(self._recent_images(r, since))
        try:
            btn.Click()
        except Exception:
            try:
                btn.GetInvokePattern().Invoke()
            except Exception as e:
                wxlog.debug("「保存」点不动：%s", type(e).__name__)
                return None
        until = min(deadline, time.time() + 12.0)
        dialog_seen = False
        while time.time() < until:
            dlg = self._save_dialog()
            if dlg is not None:
                dialog_seen = True
                if not self._fill_save_dialog(dlg, target):
                    wxlog.warning("「保存」对话框里找不到可写的「文件名:」框或「保存」按钮")
                    self._cancel_save_dialog(dlg)
                    return None
                closed = False
                end2 = time.time() + 4.0
                while time.time() < end2:
                    if self._save_dialog() is None:
                        closed = True
                        break
                    time.sleep(0.3)
                if not closed:
                    wxlog.warning("点了「保存」之后对话框还开着：那一下没点中按钮"
                                  "（旁边就是「选择文件格式」那颗下拉框），点「取消」收尾")
                    self._cancel_save_dialog(dlg)
                    return None
                end = time.time() + 8.0
                while time.time() < end:
                    if os.path.isfile(target) and os.path.getsize(target) > 0:
                        return os.path.getsize(target)
                    time.sleep(0.4)
                wxlog.warning("对话框已关，但目标目录里没出现该文件：%s",
                              os.path.dirname(target))
                return None
            new = self._new_images(
                before, {p: v for r in roots
                         for p, v in self._recent_images(r, since).items()})
            if new:
                src = max(new, key=lambda p: (os.path.getmtime(p)
                                              if os.path.exists(p) else 0))
                try:
                    with open(src, "rb") as f:
                        data = f.read()
                    if data:
                        with open(target, "wb") as f:
                            f.write(data)
                        return len(data)
                except OSError as e:
                    wxlog.debug("复制保存产物失败：%s", e)
                return None
            time.sleep(0.5)
        wxlog.warning("点了「保存」之后既没出现对话框、也没有新文件（12 秒）"
                      if not dialog_seen else "「保存」对话框处理完仍然没有文件")
        return None


    def _voice_index(self, user: str):
        known = 0
        idx = {}
        for rel, path, _ in self.db._db_files:
            if not os.path.basename(path).startswith("media_"):
                continue
            conn = self.db._open(rel)
            try:
                cids = [r[0] for r in conn.execute(
                    "SELECT rowid FROM Name2Id WHERE user_name=?", (user,))]
                if not cids:
                    continue
                known += 1
                marks = ",".join("?" * len(cids))
                for cid, svr, ln in conn.execute(
                        "SELECT chat_name_id, svr_id, length(voice_data) "
                        "FROM VoiceInfo WHERE chat_name_id IN (%s)" % marks,
                        tuple(cids)):
                    idx[str(svr)] = max(idx.get(str(svr), 0), ln or 0)
            except Exception:
                continue
            finally:
                conn.close()
        return known, idx

    @staticmethod
    def _voice_reason(svr: str, size: int, ds, known: int) -> str:
        if not svr or svr == "0":
            return "no_server_id"
        if size > 0:
            return "ok"
        if not known:
            return "session_not_in_media_index"
        if ds == 0:
            return "audio_not_downloaded"      
        if ds is None:
            return "audio_not_downloaded"
        return "audio_missing_from_media_db"   

    def list_voice_status(self, user: str,
                          limit: int = 500) -> List[dict]:
        rows = self.db.get_voice_rows(user, limit=limit)
        if not rows:
            return []
        known, idx = self._voice_index(user)
        out = []
        for r in rows:
            svr = str(r.get("server_id") or "")
            ds = r.get("download_status")
            size = idx.get(svr, 0)
            reason = self._voice_reason(svr, size, ds, known)
            out.append({
                "local_id": r.get("local_id"),
                "server_id": r.get("server_id"),
                "create_time": r.get("create_time"),
                "self_sent": r.get("real_sender_id") == 2,
                "download_status": ds,
                "available": reason == "ok",
                "bytes": size,
                "reason": reason,
                "shard": r.get("shard"),
            })
        return out

    def voice_status(self, user: str, local_id: int) -> dict:
        rows = self.db.get_voice_rows(user, limit=1, local_id=local_id)
        if not rows:
            return {"local_id": local_id, "available": False,
                    "reason": "no_voice_row", "bytes": 0,
                    "download_status": None, "server_id": None,
                    "self_sent": False, "create_time": None}
        known, idx = self._voice_index(user)
        r = rows[0]
        svr = str(r.get("server_id") or "")
        size = idx.get(svr, 0)
        ds = r.get("download_status")
        reason = self._voice_reason(svr, size, ds, known)
        return {"local_id": r.get("local_id"), "server_id": r.get("server_id"),
                "create_time": r.get("create_time"),
                "self_sent": r.get("real_sender_id") == 2,
                "download_status": ds, "available": reason == "ok",
                "bytes": size, "reason": reason}

    def download_voice(self, user: str, local_id: int, save_dir: Optional[str] = None,
                       shard: Optional[str] = None) -> Optional[str]:
        row = self.db.get_message_row(user, local_id, local_type=34, shard=shard)
        if not row or row["local_type"] != 34 or not row["server_id"]:
            wxlog.debug("语音 %s/%s 取不到：消息行缺失或没有 server_id" % (user, local_id))
            return None
        out_path = None
        for rel, path, _ in self.db._db_files:
            if not os.path.basename(path).startswith("media_"):
                continue
            conn = self.db._open(rel)
            try:
                cid = conn.execute(
                    "SELECT rowid FROM Name2Id WHERE user_name=?", (user,)
                ).fetchone()
                chat_id = cid[0] if cid else None
                if chat_id is None:
                    continue
                v = conn.execute(
                    "SELECT voice_data FROM VoiceInfo WHERE chat_name_id=? AND svr_id=? "
                    "ORDER BY create_time DESC LIMIT 1",
                    (chat_id, row["server_id"]),
                ).fetchone()
            finally:
                conn.close()
            if v and v["voice_data"]:
                out_path = self._out(save_dir, "%s_%s.silk" % (user, local_id))
                with open(out_path, "wb") as f:
                    f.write(v["voice_data"])
                return out_path
        st = self.voice_status(user, local_id)
        wxlog.debug("语音 %s/%s 取不到音频，原因=%s（download_status=%s）"
                    % (user, local_id, st.get("reason"), st.get("download_status")))
        return None

    def download_video(self, user: str, local_id: int, save_dir: Optional[str] = None,
                       shard: Optional[str] = None) -> Optional[str]:
        row = self.db.get_message_row(user, local_id, local_type=43, shard=shard)
        if not row or row["local_type"] != 43:
            return None
        pi = row.get("packed_info")
        if not isinstance(pi, bytes):
            return None
        m = re.search(rb"([0-9a-fA-F]{32})", pi)
        vid = m.group(1).decode().lower() if m else None
        base = os.path.join(self.db.account_dir, "msg", "video")
        for root, _, files in os.walk(base):
            for f in files:
                if vid and f == vid + ".mp4":
                    out = self._out(save_dir, "%s_%s.mp4" % (user, local_id))
                    with open(out, "wb") as w:
                        with open(os.path.join(root, f), "rb") as r:
                            w.write(r.read())
                    return out
        return None

    def _file_name(self, row: dict) -> Optional[str]:
        if not row["server_id"]:
            return None
        for rel, path, _ in self.db._db_files:
            if os.path.basename(path) != "message_resource.db":
                continue
            conn = self.db._open(rel)
            try:
                r = conn.execute(
                    "SELECT d.packed_info FROM MessageResourceDetail d "
                    "LEFT JOIN MessageResourceInfo i ON d.message_id=i.message_id "
                    "WHERE i.message_svr_id=? LIMIT 1",
                    (row["server_id"],),
                ).fetchone()
            finally:
                conn.close()
            if r and r["packed_info"]:
                name = r["packed_info"].decode("utf-8", "replace").strip()
                name = re.sub(r"[\r\n\x00]+", "", name)
                if "/" in name or "\\" in name:
                    name = name.split("/")[-1].split("\\")[-1]
                return name or None
            break
        return None

    def download_file(self, user: str, local_id: int, save_dir: Optional[str] = None,
                      shard: Optional[str] = None) -> Optional[str]:
        row = self.db.get_message_row(user, local_id, local_type=49, shard=shard)
        if not row or row["local_type"] != 49:
            return None
        name = self._file_name(row)
        if not name:
            return None
        base = os.path.join(self.db.account_dir, "msg", "file")
        for root, _, files in os.walk(base):
            for f in files:
                if f == name:
                    out = self._out(save_dir, "%s_%s_%s" % (user, local_id, name))
                    with open(out, "wb") as w:
                        with open(os.path.join(root, f), "rb") as r:
                            w.write(r.read())
                    return out
        return None

    @staticmethod
    def _find_preview_button(ctrl, name, max_depth=8):
        if max_depth <= 0:
            return None
        names = (name,) if isinstance(name, str) else tuple(name or ())
        for kid in ctrl.GetChildren():
            try:
                if (kid.Name or "").strip() in names:
                    return kid
                found = MediaDownloader._find_preview_button(kid, name, max_depth - 1)
                if found:
                    return found
            except Exception:
                pass
        return None

    def _harvest(self, user, md5, local_id, save_dir=None, aes_key=None,
                 xor_key=None, min_bytes=1024, note=""):
        files = self._image_files(user, md5)
        hit = files.get('original')
        if not hit or not self.original_ready(hit[1], min_bytes=min_bytes):
            return None
        try:
            data = self.decrypt_image(hit[0], aes_key, xor_key)
        except Exception as e:
            wxlog.debug("解密本机已有副本失败（%s）%s", type(e).__name__, note)
            return None
        if not data:
            return None
        if not self._image_complete(data):
            wxlog.warning("本机 ``_h.dat`` 解密后缺 JPEG/PNG 收尾标记（下到一半），"
                          "按没拿到处理%s：%d 字节", note, len(data))
            return None
        wxlog.info("本机已经有原件（%d KB），直接解密落盘%s：%s",
                   len(data) // 1024, note, hit[0])
        return self._write_decrypted(data, "%s_%s" % (user, local_id), save_dir)

    def download_image_original(self, user: str, local_id: int, save_dir: Optional[str] = None,
                              aes_key: Optional[str] = None, xor_key: Optional[int] = None,
                              timeout: float = 30.0, chat_name: Optional[str] = None,
                              min_bytes: int = 1024, scroll: bool = True,
                              max_scrolls: int = 6,
                              shard: Optional[str] = None) -> Optional[str]:
        row = self.db.get_message_row(user, local_id, local_type=3, shard=shard)
        if not row or row["local_type"] != 3:
            wxlog.warning("原图取不到：消息 %s/%s 不是图片行" % (user, local_id))
            return None
        md5 = self._img_md5(row)
        if not md5:
            wxlog.warning("原图取不到：%s/%s 的内容里找不到图片指纹"
                          "（packed_info/content 无 32 位 hex）" % (user, local_id))
            return None
        files = self._image_files(user, md5)
        mid_sz = (files.get('mid') or (0, 0))[1]
        got0 = self._harvest(user, md5, local_id, save_dir, aes_key, xor_key,
                             min_bytes=min_bytes, note="（不触发界面）")
        if got0:
            return got0

        if self._sent_by_self(row) and mid_sz and not files.get('original'):
            wxlog.info("这条图是自己发出去的，本机只有 .dat（实测 554 条自发图片里只有 "
                       "19 条有 _h.dat）；仍然走点击路径确认一下 —— .dat 有时本身就是"
                       "预览版。只想拿本机那份的话用 download_image(tier='full')。")

        from .uia_driver import WeChatUIA
        from .guia import WinInput

        def give_up(why, *args):
            wxlog.warning(why, *args)
            return self._harvest(user, md5, local_id, save_dir, aes_key, xor_key,
                                 min_bytes=min_bytes,
                                 note="（界面这条路不通时补查到的）")

        _uia = WeChatUIA()
        if not _uia.ensure_window():
            return give_up("原图取不到：UIA 主窗拿不到（微信没登录/没前台，"
                           "或控件树没物化——看日志里有没有「控件树拿不到」那句）")
        time.sleep(1.0)

        want_chat = (chat_name or user or "").strip()
        opened = False
        cur = None
        try:
            cur = (_uia.current_chat() or "").strip()
        except Exception:
            cur = None
        if want_chat and cur == want_chat:
            opened = True
            wxlog.debug("已在会话 %r 里，跳过搜索进入", want_chat)
        wx = None
        if not opened:
            for _retry in range(3):
                try:
                    from .wx import WeChat
                    wx = WeChat()
                    opened = wx.ChatWith(want_chat)
                    time.sleep(2.0)
                    break
                except Exception as e:
                    wxlog.debug("ChatWith 第 %d 次抛错：%s: %s",
                                _retry, type(e).__name__, str(e)[:100])
                    time.sleep(1.0)
        hwnd = pid = None
        try:                              
            hwnd = wx._gui.main_hwnd or None
            pid = wx._gui.pid or None
        except Exception:
            pass
        if not pid:
            try:
                hs = _uia._wechat_hwnds()
                if hs:
                    hwnd = hs[0]
                    pid = _uia._pid_from_hwnd(hwnd)
            except Exception:
                pass
        if scroll and not pid:
            wxlog.warning("拿不到微信进程 id，本轮不滚动界面（避免把滚轮打进别的程序）；"
                          "要强行只在当前屏找图可以传 scroll=False")
        scroll_ok = bool(scroll and pid)

        clicked = False
        path_got = None           
        saved_plain = None        
        try:
            time.sleep(1.0)
            lst = _uia._message_list()
            if lst is None:
                wxlog.debug("消息列表不在树里（主窗大概率停在朋友圈页），"
                            "点「微信」标签回聊天页再试一次")
                try:
                    _uia.back_to_chat_tab()
                    time.sleep(1.0)
                    try:
                        from .wx import WeChat
                        (wx if wx is not None else WeChat()).ChatWith(want_chat)
                    except Exception as e:
                        wxlog.debug("回聊天页后重新进会话失败：%s", type(e).__name__)
                    time.sleep(1.5)
                    lst = _uia._message_list()
                except Exception as e:
                    wxlog.debug("back_to_chat_tab 抛错：%s", type(e).__name__)
            if lst is None:
                return give_up(
                    "消息列表没渲染出来，原图取不到：会话 %r 大概率没打开"
                    "（主窗停在朋友圈页且点回「微信」标签也没能恢复，"
                    "或 user 传成了显示名导致搜索不命中）" % (chat_name or user,))
            inp = WinInput()

            lst_rect = lst.BoundingRectangle
            wxlog.debug("消息列表 rect=(%d,%d,%d,%d) ChatWith=%s",
                        lst_rect.left, lst_rect.top, lst_rect.right,
                        lst_rect.bottom, opened)
            deadline = time.time() + max(3.0, float(timeout))
            db_seq = []
            try:
                recent = self.db.get_messages(user, limit=400)       
                db_seq = [{"kind": self._DB_ROW_KIND.get(r.get("type") or ""),
                           "content": r.get("content") or "",
                           "local_id": r.get("local_id")}
                          for r in reversed(recent)]                 
                db_seq = [d for d in db_seq if d["kind"]]
            except Exception as e:
                wxlog.debug("取历史消息失败（%s），只能按图片计数尝试", type(e).__name__)
            target_ch = None
            note = "no-db"
            if db_seq:
                try:
                    target_ch, note = self._locate_image_row(
                        local_id, lst, db_seq, _uia, hwnd, pid,
                        min(deadline, time.time() + max(3.0, float(timeout) * 0.5)),
                        max_scrolls=max(0, int(max_scrolls)) if scroll_ok else 0)
                except Exception as e:
                    wxlog.debug("定位图片行抛错（%s），退回按图片计数", type(e).__name__)
                    note = "error"
            ui = self._visible_rows(lst)     
            images = [_c for k, _n, _c in ui if k == "image"]
            wxlog.debug("可视消息行 %d 行（图片行 %d 行）定位结果=%s ChatWith=%s",
                        len(ui), len(images), note, opened)
            if not images:
                return give_up("可视区里没有图片气泡（定位结果：%s）：消息表有这条图，"
                               "但它没渲染出来——把窗口滚到那条消息附近再试" % note)
            if target_ch is not None and any(target_ch is c for _k, _n, c in ui):
                order = [target_ch] + [c for c in images if c is not target_ch]
                wxlog.debug("按数据库行序列认出目标：可视第 %d/%d 行（比对窗口 %d 行）",
                            [c for _k, _n, c in ui].index(target_ch) + 1,
                            len(ui), len(db_seq))
            else:
                n_newer = self._newer_image_count(user, row.get("sort_seq"))
                order = self._order_bubbles(
                    [(ch, ch.BoundingRectangle.top) for ch in images], n_newer)
                wxlog.debug("没认出具体哪一行（%s）：目标下面有 %d 张更新的图，可视气泡 %d 个，"
                            "按此排定尝试顺序", note, n_newer, len(order))
            is_self = self._sent_by_self(row)
            before = {h for h, _w in self._preview_windows()}
            if before:
                wxlog.warning("屏幕上已有 %d 个预览窗：本轮只把新出现的窗口算作点开成功"
                              "（先手动关掉再跑，判据更干净）", len(before))

            for img_ch in order:
                if time.time() >= deadline:
                    wxlog.warning("原件取不到：等待超过 timeout=%.0fs，还剩 %d 个气泡没试",
                                  timeout, len(order))
                    break
                done = self._harvest(user, md5, local_id, save_dir, aes_key, xor_key,
                                     min_bytes=min_bytes,
                                     note="（点下一张之前查到的，不再多点了）")
                if done:
                    return done
                r = img_ch.BoundingRectangle
                cy = int((r.top + r.bottom) / 2)
                preview_win = btn = None
                for cx in self._bubble_click_xs(r, is_self):
                    if time.time() >= deadline:
                        break
                    wxlog.debug("点击图缩略图 (%d,%d) 行=(%d,%d,%d,%d) 自己发的=%s",
                                cx, cy, r.left, r.top, r.right, r.bottom, is_self)
                    inp.real_click(cx, cy)
                    until = min(deadline, time.time() + 8.0)
                    while time.time() < until:
                        fresh = [(h, w) for h, w in self._preview_windows()
                                 if h not in before]
                        for _h, w in fresh:
                            b = self._find_preview_button(
                                w, (self.ZOOM_REQUEST, self.ZOOM_SHOWN))
                            if b is not None:
                                preview_win, btn = w, b
                                break
                            if preview_win is None:
                                preview_win = w    
                        if btn is not None:
                            break
                        time.sleep(0.5)
                    if preview_win is not None:
                        break
                    if time.time() < deadline:
                        wxlog.debug("这一侧没点开，试该行的另一侧")

                if preview_win is None:
                    wxlog.debug("点击后没出现新的预览窗（点偏了 / 点的不是这张图），换下一个气泡")
                    continue
                zoom_name = (btn.Name or "").strip() if btn is not None else ""
                if zoom_name == self.ZOOM_REQUEST:
                    try:
                        btn.Click()
                    except Exception:
                        from wechatauto import rhythm
                        btn_r = btn.BoundingRectangle
                        zx, zy = rhythm.point((btn_r.left, btn_r.top,
                                               btn_r.right, btn_r.bottom))
                        inp.real_click(zx, zy)
                else:
                    wxlog.debug("预览窗缩放键状态=%r（不是「%s」），不点它，等本机出现那一档",
                                zoom_name or "没有这颗按钮", self.ZOOM_REQUEST)

                got = self._wait_tier(user, md5, min_bytes,
                                      min(deadline, time.time() + max(5.0, timeout / 3.0)),
                                      tiers=("original",))
                if got:
                    wxlog.debug("已拿到原件那一档：%s（%d KB）", got[1], got[2] // 1024)
                    path_got = got[1]
                    clicked = True
                    break
                done2 = self._harvest(user, md5, local_id, save_dir, aes_key, xor_key,
                                      min_bytes=min_bytes,
                                      note="（等档超时之后查到的）")
                if done2:
                    return done2
                saved = self._save_via_button(
                    preview_win, save_dir, "%s_%s" % (user, local_id),
                    deadline, time.time(),
                    ref_thumb=(self._image_files(user, md5).get('thumb') or (0, 0))[1],
                    ref_mid=mid_sz)
                if saved:
                    saved_plain = saved
                    clicked = True
                    break
                wxlog.debug("点过之后要的那一档仍没出现（或还是半截文件），换下一个气泡")
        except Exception as e:
            wxlog.warning("原图流程异常：%s: %s（本轮按取不到处理）",
                          type(e).__name__, str(e)[:200])

        if not clicked:
            st = self.image_status(user, local_id)
            return give_up("原件取不到：本机档位=%s reason=%s；"
                           "可能是气泡不在可视区、预览窗没弹、或微信侧没回数据",
                           st.get('tiers'), st.get('reason'))
        if saved_plain:
            return saved_plain
        if not path_got:
            return give_up("点过界面但没拿到文件路径：%s/%s", user, local_id)
        return self._write_decrypted(self.decrypt_image(path_got, aes_key, xor_key),
                                     "%s_%s" % (user, local_id), save_dir)

    def download_media(self, user: str, local_id: int, save_dir: Optional[str] = None) -> Optional[str]:
        rows = self.db.get_message_rows_for_media(user, local_id)
        for row in rows:
            t = row["local_type"]
            sd = row.get("shard") or None
            if t == 3:
                return self.download_image(user, local_id, save_dir, shard=sd)
            if t == 34:
                return self.download_voice(user, local_id, save_dir, shard=sd)
            if t == 43:
                return self.download_video(user, local_id, save_dir, shard=sd)
            if t == 49:
                return self.download_file(user, local_id, save_dir, shard=sd)
        return None
