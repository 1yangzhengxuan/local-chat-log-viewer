
from __future__ import annotations

import ctypes
import glob
import hashlib
import hmac as hmac_mod
import json
import os
import queue
import re
import shutil
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import unicodedata
from ctypes import wintypes
from typing import Dict, List, Optional, Tuple

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from wechatauto.logger import wxlog

PAGE_SZ = 4096
RESERVE_SZ = 80  
STAMP_VERSION = 3  
CONFIG_CIPHER_NAME = b"com.Tencent.WCDB.Config.Cipher"
CONFIG_XOR_MASK = bytes.fromhex(
    "d2c7442458020000004889442450488b"
    "450048844c2448488944254048584c24"
)
HEX_LITERAL_RE = re.compile(rb"[xX]'([0-9a-fA-F]{64,192})'")

MASTER_DLL_PATTERN = bytes.fromhex(
    "83ec404889d64889cb0f57c00f1142100f11024c8bb1c8020000"
    "4883b9d0020000107209488b9bb8020000eb074881c3b8020000"
    "4d85f60f880a0200004983fe10736d4c89761048c746180f0000"
    "000f10030f110648b8"
)
MASTER_DLL_VERIFY = (b"488944242048b8", b"488944242848b8", b"488944243048b8")
CFG_LANDMARK = b"global_config"   
CFG_PTR_BACK = 0x138              
CFG_OFFSET = 0x68                 
CFG_DWORD_OFF = 0x40              
CFG_WXID_OFF = 0x48               
CFG_CIPHER_OFF = 0x2B8            

MSG_TYPE_NAMES = {
    1: "文本",
    3: "图片",
    34: "语音",
    43: "视频",
    47: "动画表情",
    48: "位置",
    49: "文件/链接/卡片",
    50: "音视频通话",          
    10000: "系统消息",
    11000: "动画表情",         
    8594229559345: "红包",     
}


class _MBI(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wintypes.DWORD),
        ("__alignment1", wintypes.DWORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wintypes.DWORD),
        ("Protect", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("__alignment2", wintypes.DWORD),
    ]


class _MODULEENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("th32ModuleID", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("GlblcntUsage", wintypes.DWORD),
        ("ProccntUsage", wintypes.DWORD),
        ("modBaseAddr", ctypes.c_void_p),
        ("modBaseSize", wintypes.DWORD),
        ("hModule", wintypes.HMODULE),
        ("szModule", ctypes.c_wchar * 256),
        ("szExePath", ctypes.c_wchar * 260),
    ]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.VirtualQueryEx.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(_MBI), ctypes.c_size_t,
]
_k32.VirtualQueryEx.restype = ctypes.c_size_t
_k32.ReadProcessMemory.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
    ctypes.POINTER(ctypes.c_size_t),
]


def _md5_hex(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def _is_malformed(exc) -> bool:
    return isinstance(exc, sqlite3.DatabaseError) and "malformed" in str(exc).lower()


def _row_get(r, key, default=None):
    try:
        return r[key]
    except (KeyError, IndexError):
        return default


def _pbkdf2(passwd: bytes, salt: bytes, iters: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha512", passwd, salt, iters, dklen=32)


def _aes_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return dec.update(data) + dec.finalize()


def _split_key(key: bytes) -> Tuple[bytes, Optional[bytes]]:
    if len(key) == 48:
        return key[:32], key[32:]
    return key, None


def _verify_enc_key(enc_key: bytes, page1: bytes, salt: Optional[bytes] = None) -> bool:
    if len(page1) < PAGE_SZ:
        return False
    if len(enc_key) == 48 and salt is None:
        enc_key, salt = enc_key[:32], enc_key[32:]
    if salt is None:
        salt = page1[:16]
    elif len(salt) != 16:
        return False
    mac_salt = bytes(b ^ 0x3A for b in salt)
    mac_key = _pbkdf2(enc_key, mac_salt, 2)
    hmac_data = page1[16: PAGE_SZ - RESERVE_SZ + 16]
    stored_hmac = page1[PAGE_SZ - 64: PAGE_SZ]
    hm = hmac_mod.new(mac_key, hmac_data, hashlib.sha512)
    hm.update(struct.pack("<I", 1))
    return hm.digest() == stored_hmac


def _sqlite_text_factory(data: bytes):
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data


def _find_weixin_module(pid: int) -> Optional[Tuple[int, int, str]]:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.Module32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MODULEENTRY32W)]
    k32.Module32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MODULEENTRY32W)]
    snap = k32.CreateToolhelp32Snapshot(0x08 | 0x10, pid)
    if not snap or snap == -1 or snap == (1 << 64) - 1:
        return None
    try:
        me = _MODULEENTRY32W()
        me.dwSize = ctypes.sizeof(me)
        ok = k32.Module32FirstW(snap, ctypes.byref(me))
        while ok:
            if me.szModule and me.szModule.lower() == "weixin.dll":
                return (me.modBaseAddr or 0), me.modBaseSize, me.szExePath
            me.dwSize = ctypes.sizeof(me)
            ok = k32.Module32NextW(snap, ctypes.byref(me))
    finally:
        k32.CloseHandle(snap)
    return None


def _extract_movabs_xor_key(dll_path: str) -> Optional[bytes]:
    try:
        with open(dll_path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    hit = data.find(MASTER_DLL_PATTERN)
    if hit < 0:
        return None
    take = min(200, len(data) - hit)
    hex_txt = data[hit:hit + take].hex()
    hex_txt = hex_txt[len(MASTER_DLL_PATTERN) * 2:]  
    key = ""
    for vf in MASTER_DLL_VERIFY:
        if len(hex_txt) < 30 or hex_txt[16:30] != vf.decode():
            return None
        key += hex_txt[0:16]
        hex_txt = hex_txt[30:]
    if len(hex_txt) < 16:
        return None
    key += hex_txt[0:16]
    try:
        return bytes.fromhex(key)
    except ValueError:
        return None


def _read_remote_string(h, read, addr: int) -> str:
    sz_buf = read(addr + 16, 8)
    if not sz_buf:
        return ""
    size = struct.unpack_from("<Q", sz_buf)[0]
    if size <= 0 or size > 0x7FFFFFFF:
        return ""
    if size <= 15:
        data = read(addr, size)
    else:
        p_buf = read(addr, 8)
        if not p_buf:
            return ""
        data = read(struct.unpack_from("<Q", p_buf)[0], size)
    if not data:
        return ""
    return data[:size].decode("utf-8", "replace")


def _read_remote_bytes(h, read, addr: int) -> Optional[bytes]:
    sz_buf = read(addr + 16, 8)
    if not sz_buf:
        return None
    size = struct.unpack_from("<Q", sz_buf)[0]
    if size <= 0 or size > 0x400:
        return None
    cap_buf = read(addr + 24, 4)
    cap = struct.unpack_from("<I", cap_buf)[0] if cap_buf else 0
    if (cap | 0xF) == 0xF:
        data = read(addr, size)          
    else:
        p_buf = read(addr, 8)
        if not p_buf:
            return None
        data = read(struct.unpack_from("<Q", p_buf)[0], size)
    if not data or len(data) != size:
        return None
    return data[:size]


def extract_master_key_from_cfg(pid: int) -> Optional[Tuple[str, int, str]]:
    base, mod_size, dll_path = _find_weixin_module(pid) or (0, 0, "")
    if not base or not dll_path or mod_size <= 0 or mod_size >= 0x40000000:
        return None
    h = _k32.OpenProcess(0x0010 | 0x0400, False, pid)
    if not h:
        return None
    try:
        def read(addr: int, n: int):
            buf = ctypes.create_string_buffer(n)
            br = ctypes.c_size_t(0)
            if _k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, n, ctypes.byref(br)) and br.value:
                return buf.raw[: br.value]
            return None

        image = read(base, mod_size)
        if not image or len(image) != mod_size:
            return None
        pos = -1
        for i in range(len(image) - 8, 0, -8):
            if struct.unpack_from("<I", image, i)[0] == len(CFG_LANDMARK):
                cap = struct.unpack_from("<I", image, i + 8)[0]
                if cap and (cap | 0xF) == 0xF and i - 16 >= 0:
                    if image[i - 16:i - 16 + len(CFG_LANDMARK)] == CFG_LANDMARK:
                        pos = i
                        break
        if pos < 0:
            return None
        v18_buf = read(base + pos - CFG_PTR_BACK, 8)
        if not v18_buf:
            return None
        v18 = struct.unpack_from("<Q", v18_buf)[0]
        cfg_buf = read(v18 + CFG_OFFSET, 8)
        if not cfg_buf:
            return None
        cfg = struct.unpack_from("<Q", cfg_buf)[0]
        if not (0x10000 <= cfg < 0x800000000000):
            return None
        dw_buf = read(cfg + CFG_DWORD_OFF, 4)
        cfg_dword = struct.unpack_from("<I", dw_buf)[0] if dw_buf else 0
        wxid = _read_remote_string(h, read, cfg + CFG_WXID_OFF)
        cipher = _read_remote_bytes(h, read, cfg + CFG_CIPHER_OFF)
        if not cipher:
            return None
        material = _extract_movabs_xor_key(dll_path)
        if not material or len(material) != len(cipher):
            return None
        master = bytes(a ^ b for a, b in zip(cipher, material))
        return master.hex(), cfg_dword, wxid
    finally:
        _k32.CloseHandle(h)


def _decrypt_page(enc_key: bytes, page: bytes, pgno: int) -> bytes:
    iv = page[PAGE_SZ - RESERVE_SZ: PAGE_SZ - RESERVE_SZ + 16]
    if pgno == 1:
        if len(enc_key) == 48:
            enc = page[16: PAGE_SZ - RESERVE_SZ]
            return page[:16] + _aes_cbc_decrypt(enc_key[:32], iv, enc) + b"\x00" * RESERVE_SZ
        enc = page[16: PAGE_SZ - RESERVE_SZ]
        return b"SQLite format 3\x00" + _aes_cbc_decrypt(enc_key, iv, enc) + b"\x00" * RESERVE_SZ
    enc = page[: PAGE_SZ - RESERVE_SZ]
    return _aes_cbc_decrypt(enc_key[:32] if len(enc_key) == 48 else enc_key, iv, enc) + b"\x00" * RESERVE_SZ


def _looks_like_text(t: str) -> bool:
    if not t:
        return False
    bad = 0
    printable = 0
    for ch in t:
        if ch in "\n\r\t":
            printable += 1
            continue
        if unicodedata.category(ch) in ("Cc", "Co", "Cs", "Cn"):
            bad += 1
        else:
            printable += 1
    if printable / len(t) < 0.7:
        return False
    return bad / len(t) <= 0.1


def _extract_text_from_blob(content: bytes) -> Optional[str]:
    def _try_off(off: int) -> Optional[str]:
        if off >= len(content):
            return None
        chunk = content[off:]
        if b"\x01\x00" in chunk:
            chunk = chunk.split(b"\x01\x00")[0]
        try:
            t = chunk.decode("utf-8")
        except UnicodeDecodeError:
            return None
        t = re.sub(r"[\x00-\x09\x0b\x0c\x0e-\x1f\x7f]+", "", t).strip()
        if not t:
            return None
        if not _looks_like_text(t):
            return None
        return t

    t = _try_off(10)
    if t:
        return t
    for off in range(0, min(16, len(content))):
        if off == 10:
            continue
        t = _try_off(off)
        if t:
            return t
    return None


_ZSTD_MODULE = None


def _get_zstd_module():
    global _ZSTD_MODULE
    if _ZSTD_MODULE is not None:
        return _ZSTD_MODULE
    for mod_name in ("zstandard", "zstd"):
        try:
            _ZSTD_MODULE = __import__(mod_name)
            return _ZSTD_MODULE
        except Exception:
            continue
    _ZSTD_MODULE = False
    return None


def _zstd_decompress(zstd, content: bytes) -> Optional[str]:
    if not content:
        return None
    try:
        dctx = zstd.ZstdDecompressor()
        decompressed = dctx.decompress(content, max_output_size=200000)
        if not decompressed:
            return None
        text = decompressed.decode("utf-8", "ignore").strip()
        return text if text else None
    except Exception:
        return None


def _find_account_dirs(db_dir: str) -> List[str]:
    out = []
    try:
        for name in os.listdir(db_dir):
            p = os.path.join(db_dir, name, "db_storage")
            if os.path.isdir(p):
                out.append(os.path.join(db_dir, name))
    except OSError:
        pass
    return sorted(out)


class WeChatDB:

    def __init__(
        self,
        db_dir: Optional[str] = None,
        keys_file: Optional[str] = None,
        workdir: Optional[str] = None,
        account: Optional[str] = None,
        master_key: Optional[str] = None,
    ):
        self.db_dir = db_dir or auto_detect_db_dir()
        if not self.db_dir:
            raise RuntimeError("未找到微信数据库目录，请通过 db_dir 参数手动指定")
        self.account = account or self._pick_account()
        self.account_dir = os.path.join(self.db_dir, self.account)
        self.workdir = workdir or os.path.join(
            tempfile.gettempdir(), "wechatauto_db", self.account
        )
        self.keys_file = keys_file or os.path.join(self.workdir, "keys.json")
        self._keys: Dict[str, bytes] = {}
        self._db_files = self._collect_db_files()
        self.master_key: Optional[str] = None
        self.cfg_dword: Optional[int] = None
        self._load_or_extract_keys(master_key=master_key)

    def _pick_account(self) -> str:
        candidates = []
        for d in _find_account_dirs(self.db_dir):
            if os.path.isdir(os.path.join(d, "db_storage")):
                recent = max(
                    (
                        os.path.getmtime(os.path.join(root, f))
                        for root, _, files in os.walk(os.path.join(d, "db_storage"))
                        for f in files
                        if f.endswith(".db") and not f.endswith("-wal")
                    ),
                    default=0,
                )
                candidates.append((recent, os.path.basename(d)))
        if not candidates:
            raise RuntimeError("未找到任何已登录账号的数据库")
        candidates.sort(reverse=True)
        return candidates[0][1]

    def _collect_db_files(self) -> List[Tuple[str, str, int]]:
        files = []
        base = os.path.join(self.account_dir, "db_storage")
        for root, _, names in os.walk(base):
            if os.path.normcase(os.path.relpath(root, base)).startswith("migrate"):
                continue
            for name in names:
                if not name.endswith(".db") or name.endswith("-wal") or name.endswith("-shm"):
                    continue
                path = os.path.join(root, name)
                files.append((os.path.relpath(path, base), path, os.path.getsize(path)))
        return files

    @property
    def wxid(self) -> str:
        return re.sub(r"_\w{4}$", "", self.account)

    def get_self_info(self) -> dict:
        for rel, path, _ in self._db_files:
            if os.path.basename(path) != "contact.db":
                continue
            conn = self._open(rel)
            row = conn.execute(
                "SELECT username, nick_name, remark FROM contact WHERE username=? LIMIT 1",
                (self.wxid,),
            ).fetchone()
            if row:
                return {"username": row[0], "nick_name": row[1], "remark": row[2]}
        return {"username": self.wxid, "nick_name": "", "remark": ""}

    KDF_ITER = 256000  

    def _try_other_accounts(self) -> bool:
        try:
            dirs = [d for d in _find_account_dirs(self.db_dir)
                    if os.path.basename(d) != self.account]
        except Exception:
            return False
        if not dirs:
            return False

        master = self.master_key
        if not master:
            try:
                auto = self.extract_master_key()
            except Exception:
                auto = None
            if auto:
                master = auto[0]
                self.master_key = master
        if not master:
            return False

        def probe(acct: str):
            acct_dir = os.path.join(self.db_dir, acct)
            workdir = os.path.join(tempfile.gettempdir(), "wechatauto_db", acct)
            keys_file = os.path.join(workdir, "keys.json")
            saved = (self.account, self.account_dir, self._db_files, self.workdir,
                     self.keys_file, self._keys)
            try:
                self.account, self.account_dir = acct, acct_dir
                self._db_files = self._collect_db_files()
                self.workdir, self.keys_file = workdir, keys_file
                self._keys = {}
                if os.path.exists(keys_file):
                    self._keys.update(self._load_key_cache(keys_file))
                if not any(self._key_works(rel) for rel, _, _ in self._db_files):
                    self._keys.update(self.derive_keys_from_master(master))
                ok = sum(1 for rel, _, _ in self._db_files if self._key_works(rel))
                return ok, dict(self._keys), list(self._db_files), workdir, keys_file
            except Exception:
                return 0, {}, [], workdir, keys_file
            finally:
                (self.account, self.account_dir, self._db_files, self.workdir,
                 self.keys_file, self._keys) = saved

        cur_ok = sum(1 for rel, _, _ in self._db_files if self._key_works(rel))
        best = None
        for d in dirs:
            ok, keys, files, workdir, keys_file = probe(os.path.basename(d))
            if ok and (best is None or ok > best[0]):
                best = (ok, os.path.basename(d), keys, files, workdir, keys_file)
        if best is None or best[0] <= cur_ok:
            return False

        ok, acct, keys, files, workdir, keys_file = best
        self.account = acct
        self.account_dir = os.path.join(self.db_dir, acct)
        self._keys, self._db_files = keys, files
        self.workdir, self.keys_file = workdir, keys_file
        try:
            os.makedirs(self.workdir, exist_ok=True)
            self._save_keys()
        except Exception:
            pass
        print("[wechatauto] 已自动切换账号目录: %s（%d 个库可用密钥）" % (acct, ok),
              file=sys.stderr)
        return True

    def _load_or_extract_keys(self, master_key: Optional[str] = None) -> None:
        if master_key:
            self._keys.update(self.derive_keys_from_master(master_key))
            self.master_key = master_key
            self.cfg_dword = None
            self._save_keys()
        else:
            self.master_key = None
            self.cfg_dword = None
            
            cache_paths = []
            sf = self._stable_key_file()
            if sf:
                cache_paths.append(sf)
            cache_paths.append(self.keys_file)
            for cp in cache_paths:
                if not os.path.exists(cp):
                    continue
                for rel, key in self._load_key_cache(cp).items():
                    self._keys.setdefault(rel, key)
            if self._keys:
                valid: Dict[str, bytes] = {}
                for rel, k in self._keys.items():
                    try:
                        if self._key_works(rel):
                            valid[rel] = k
                    except Exception:
                        continue          
                self._keys = valid
                for rel in list(self._keys):
                    k = self._keys[rel]
                    if len(k) != 48:
                        continue
                    try:
                        with open(self._db_path(rel), "rb") as f:
                            _p1 = f.read(PAGE_SZ)
                    except Exception:
                        continue
                    if _verify_enc_key(k[:32], _p1):
                        self._keys[rel] = k[:32]
                self._save_keys()
            
            missing = [
                rel for rel, path, _ in self._db_files
                if rel not in self._keys or not self._key_works(rel)
            ]
            
            if missing:
                extracted = self.extract_keys()
                self._keys.update(extracted)
                self._save_keys()
            
            if self.cfg_dword is None:
                auto = self.extract_master_key()
                if auto:
                    _, cfg_dword, _ = auto
                    self.cfg_dword = cfg_dword
            
            missing = [
                rel for rel, path, _ in self._db_files
                if rel not in self._keys or not self._key_works(rel)
            ]
            
            if missing:
                auto = self.extract_master_key()
                if auto:
                    master, cfg_dword, _ = auto
                    derived = self.derive_keys_from_master(master)
                    self.cfg_dword = cfg_dword
                    if derived:
                        self.master_key = master
                        self._keys.update(derived)
                        self._save_keys()
                    else:
                        import sys as _sys
                        print(
                            "[wechatauto] 提示: cfg 主密钥无法复现任何库密钥"
                            "（微信 4.1.13+ 已知问题，cfg 路径已不可信）。当前依赖 "
                            "Config.Cipher 内存扫描；若扫描也失败，请运行 "
                            "python -m wechatauto.diagnose_keys",
                            file=_sys.stderr,
                        )
        def _still_now():
            return [rel for rel, _, _ in self._db_files if not self._key_works(rel)]

        still = _still_now()
        if still and self._try_other_accounts():
            still = _still_now()
        if still:
            try:
                cands = self._all_key_candidates()
            except Exception:
                cands = set()
            if cands and self._select_account_by_keys(cands):
                still = _still_now()
        if still:
            import sys as _sys
            total = len(self._db_files)
            print(
                "[wechatauto] 警告: 以下库无可用密钥，无法解密: %s"
                % ", ".join(still),
                file=_sys.stderr,
            )
            print(
                "[wechatauto] 已加载 %d/%d 个密钥 (缓存: %s)。请确认微信已登录，"
                "可运行 python -m wechatauto.diagnose_keys 排查"
                % (total - len(still), total, self.keys_file),
                file=_sys.stderr,
            )
            try:
                accounts = sorted(os.path.basename(d)
                                  for d in _find_account_dirs(self.db_dir))
            except Exception:
                accounts = []
            if len(accounts) > 1:
                print(
                    "[wechatauto]  >> 检测到多个微信账号目录: %s；当前使用: %s。"
                    "若仍报错，请用 WeChatDB(account=\"当前登录账号\") 显式指定"
                    % (", ".join(accounts), self.account),
                    file=_sys.stderr,
                )
        self.unkeyed = still

    def derive_keys_from_master(self, master_hex: str) -> Dict[str, bytes]:
        try:
            master = bytes.fromhex(master_hex)
        except ValueError:
            raise ValueError("主密钥必须为 64 位 hex 字符串")
        if len(master) != 32:
            raise ValueError("主密钥必须为 32 字节(64 位 hex)")
        keys: Dict[str, bytes] = {}
        for rel, path, _ in self._db_files:
            try:
                with open(path, "rb") as f:
                    page1 = f.read(PAGE_SZ)
            except OSError:
                continue
            if len(page1) < PAGE_SZ:
                continue
            derived = _pbkdf2(master, page1[:16], self.KDF_ITER)
            if _verify_enc_key(derived, page1):
                keys[rel] = derived
        return keys

    def extract_master_key(self) -> Optional[Tuple[str, int, str]]:
        pids = self._find_weixin_pids()
        for pid in pids:
            got = extract_master_key_from_cfg(pid)
            if got:
                return got
        return None

    def _key_works(self, rel: str) -> bool:
        key = self._keys.get(rel)
        if not key:
            return False
        try:
            path = self._db_path(rel)
            with open(path, "rb") as f:
                page1 = f.read(PAGE_SZ)
        except Exception:
            return False
        return _verify_enc_key(key, page1)

    def _db_path(self, rel: str) -> str:
        for r, path, _ in self._db_files:
            if r == rel:
                return path
        raise KeyError(rel)

    def extract_keys(self) -> Dict[str, bytes]:
        pids = self._find_weixin_pids()
        if not pids:
            raise RuntimeError("未检测到 Weixin.exe，请先登录微信再运行")
        keys: Dict[str, bytes] = {}
        tested: set = set()
        for pid in pids:
            keys.update(self._extract_keys_pid(pid, tested))
            if len(keys) >= len(self._db_files):
                break
        return keys

    def _collect_key_candidates(self, pid: int, seen: set) -> set:
        h = _k32.OpenProcess(0x0010 | 0x0400, False, pid)
        if not h:
            return set()
        out: set = set()
        try:
            def read(addr: int, n: int):
                buf = ctypes.create_string_buffer(n)
                br = ctypes.c_size_t(0)
                if _k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, n,
                                          ctypes.byref(br)) and br.value:
                    return buf.raw[: br.value]
                return None

            needles = self._find_bytes(h, read, CONFIG_CIPHER_NAME)
            pairs = [
                struct.pack("<Q", addr) + struct.pack("<Q", len(CONFIG_CIPHER_NAME))
                for addr in needles
            ]
            for pair in pairs:
                for qaddr in self._find_bytes(h, read, pair):
                    node = read(qaddr - 0x10, 0x50)
                    if not node or len(node) < 0x40:
                        continue
                    if struct.unpack_from("<Q", node, 0x10)[0] not in needles:
                        continue
                    if struct.unpack_from("<Q", node, 0x18)[0] != len(CONFIG_CIPHER_NAME):
                        continue
                    config_ptr = struct.unpack_from("<Q", node, 0x28)[0]
                    if not (0x10000 <= config_ptr < 0x800000000000):
                        continue
                    obj = read(config_ptr + 0x88, 0x28)
                    if not obj or len(obj) < 0x18:
                        continue
                    data_ptr = struct.unpack_from("<Q", obj, 0x8)[0]
                    data_len = struct.unpack_from("<Q", obj, 0x10)[0]
                    if not (0 < data_len <= 1024 and 0x10000 <= data_ptr < 0x800000000000):
                        continue
                    blob = read(data_ptr, int(data_len))
                    if not blob or len(blob) != data_len:
                        continue
                    decoded = bytes(
                        v ^ CONFIG_XOR_MASK[i % len(CONFIG_XOR_MASK)]
                        for i, v in enumerate(blob)
                    )
                    for m in HEX_LITERAL_RE.finditer(decoded):
                        run = m.group(1).decode().lower()
                        starts = [0]
                        if len(run) > 96:
                            starts += list(range(0, len(run) - 63, 32))
                            starts.append(len(run) - 64)
                        for s in dict.fromkeys(starts):
                            if s + 64 > len(run):
                                continue
                            cand = bytes.fromhex(run[s:s + 64])
                            if cand in seen or not self._probable_key(cand):
                                continue
                            seen.add(cand)
                            out.add((cand, None))
                            if s + 96 <= len(run):
                                out.add((cand, bytes.fromhex(run[s + 64: s + 96])))
        finally:
            _k32.CloseHandle(h)
        return out

    def _all_key_candidates(self) -> set:
        seen: set = set()
        out: set = set()
        for pid in self._find_weixin_pids():
            try:
                out |= self._collect_key_candidates(pid, seen)
            except Exception:
                continue
        return out

    def _keys_from_candidates(self, cands) -> Dict[str, bytes]:
        keys: Dict[str, bytes] = {}
        for cand, salt in cands:
            for rel, path, _ in self._db_files:
                if rel in keys:
                    continue
                try:
                    with open(path, "rb") as f:
                        page1 = f.read(PAGE_SZ)
                except OSError:
                    continue
                if _verify_enc_key(cand, page1):
                    keys[rel] = cand                      
                    break
                if salt and _verify_enc_key(cand, page1, salt=salt):
                    keys[rel] = cand + salt               
                    break
        return keys

    def _select_account_by_keys(self, cands) -> bool:
        if not cands:
            return False
        best = None
        try:
            dirs = _find_account_dirs(self.db_dir)
        except Exception as exc:
            wxlog.debug(f'枚举账号目录失败，跳过账号自愈：{exc!r}')
            return False
        for d in dirs:
            acct = os.path.basename(d)
            saved = (self.account, self.account_dir, self._db_files, self.workdir,
                     self.keys_file, self._keys)
            try:
                self.account, self.account_dir = acct, d
                self.workdir = os.path.join(tempfile.gettempdir(), "wechatauto_db", acct)
                self.keys_file = os.path.join(self.workdir, "keys.json")
                self._db_files = self._collect_db_files()
                if not self._db_files:
                    continue
                merged = {}
                if self.master_key:
                    try:
                        merged.update(self.derive_keys_from_master(self.master_key))
                    except Exception:
                        pass
                merged.update(self._keys_from_candidates(cands))
                ok = len(merged)
                if ok and (best is None or ok > best[0]):
                    best = (ok, acct, merged, list(self._db_files))
            except Exception:
                continue
            finally:
                (self.account, self.account_dir, self._db_files, self.workdir,
                 self.keys_file, self._keys) = saved
        if best is None:
            return False
        cur = sum(1 for rel, _, _ in self._db_files if self._key_works(rel))
        if best[0] <= cur:
            return False
        ok, acct, keys, files = best
        self.account = acct
        self.account_dir = os.path.join(self.db_dir, acct)
        self._keys, self._db_files = keys, files
        self.workdir = os.path.join(tempfile.gettempdir(), "wechatauto_db", acct)
        self.keys_file = os.path.join(self.workdir, "keys.json")
        try:
            os.makedirs(self.workdir, exist_ok=True)
            self._save_keys()
        except Exception:
            pass
        print("[wechatauto] 已按密钥校验选定账号目录: %s（%d/%d 个库可用密钥）"
              % (acct, ok, len(files)), file=sys.stderr)
        return True

    def _find_weixin_pids(self) -> List[int]:
        import subprocess

        try:
            r = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq Weixin.exe", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, encoding="gbk", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            return []
        pids = []
        for line in (r.stdout or "").strip().splitlines():
            parts = line.strip('"').split('","')
            if len(parts) >= 2 and parts[1].isdigit():
                pids.append(int(parts[1]))
        return pids

    def _extract_keys_pid(self, pid: int, tested: set) -> Dict[str, bytes]:
        h = _k32.OpenProcess(0x0010 | 0x0400, False, pid)
        if not h:
            return {}
        try:
            def read(addr: int, n: int):
                buf = ctypes.create_string_buffer(n)
                br = ctypes.c_size_t(0)
                if _k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, n, ctypes.byref(br)) and br.value:
                    return buf.raw[: br.value]
                return None

            needles = self._find_bytes(h, read, CONFIG_CIPHER_NAME)
            pairs = [
                struct.pack("<Q", addr) + struct.pack("<Q", len(CONFIG_CIPHER_NAME))
                for addr in needles
            ]
            keys: Dict[str, bytes] = {}
            for pair in pairs:
                for qaddr in self._find_bytes(h, read, pair):
                    node = read(qaddr - 0x10, 0x50)
                    if not node or len(node) < 0x40:
                        continue
                    if struct.unpack_from("<Q", node, 0x10)[0] not in needles:
                        continue
                    if struct.unpack_from("<Q", node, 0x18)[0] != len(CONFIG_CIPHER_NAME):
                        continue
                    config_ptr = struct.unpack_from("<Q", node, 0x28)[0]
                    if not (0x10000 <= config_ptr < 0x800000000000):
                        continue
                    obj = read(config_ptr + 0x88, 0x28)
                    if not obj or len(obj) < 0x18:
                        continue
                    data_ptr = struct.unpack_from("<Q", obj, 0x8)[0]
                    data_len = struct.unpack_from("<Q", obj, 0x10)[0]
                    if not (0 < data_len <= 1024 and 0x10000 <= data_ptr < 0x800000000000):
                        continue
                    blob = read(data_ptr, int(data_len))
                    if not blob or len(blob) != data_len:
                        continue
                    decoded = bytes(
                        v ^ CONFIG_XOR_MASK[i % len(CONFIG_XOR_MASK)]
                        for i, v in enumerate(blob)
                    )
                    for m in HEX_LITERAL_RE.finditer(decoded):
                        run = m.group(1).decode().lower()
                        starts = [0]
                        if len(run) > 96:
                            starts += list(range(0, len(run) - 63, 32))
                            starts.append(len(run) - 64)
                        for s in dict.fromkeys(starts):
                            if s + 64 > len(run):
                                continue
                            cand = bytes.fromhex(run[s:s + 64])
                            if cand in tested or not self._probable_key(cand):
                                continue
                            tested.add(cand)
                            explicit = None
                            if s + 96 <= len(run):
                                explicit = bytes.fromhex(run[s + 64: s + 96])
                            salt_choices = [None]
                            if explicit:
                                salt_choices.append(explicit)
                            for salt_opt in salt_choices:
                                for rel, path, _ in self._db_files:
                                    if rel in keys:
                                        continue
                                    with open(path, "rb") as f:
                                        page1 = f.read(PAGE_SZ)
                                    if _verify_enc_key(cand, page1, salt=salt_opt):
                                        keys[rel] = cand + (salt_opt or b"")
                                        break
        finally:
            _k32.CloseHandle(h)
        return keys

    @staticmethod
    def _probable_key(b: bytes) -> bool:
        return (
            len(b) == 32
            and len(set(b)) >= 15
            and b not in {b"\x00" * 32, b"\xff" * 32}
        )

    @staticmethod
    def _find_bytes(h, read, needle: bytes) -> List[int]:
        hits = []
        addr = 0
        while True:
            mbi = _MBI()
            r = _k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
            if r == 0:
                break
            if (
                mbi.State == 0x1000
                and (mbi.Protect & 0xFF) & 0xE6
                and not (mbi.Protect & 0x100)
                and 0 < mbi.RegionSize < 0x10000000
            ):
                buf = read(mbi.BaseAddress or 0, mbi.RegionSize)
                if buf:
                    base = mbi.BaseAddress or 0
                    pos = 0
                    while True:
                        pos = buf.find(needle, pos)
                        if pos < 0:
                            break
                        hits.append(base + pos)
                        pos += 1
            addr = (mbi.BaseAddress or 0) + mbi.RegionSize
        return hits

    def _stable_key_dirs(self) -> List[str]:
        dirs = []
        env = os.environ.get("WECHATAUTO_KEYS_DIR")
        if env:
            dirs.append(env)
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("USERPROFILE")
        if base:
            dirs.append(os.path.join(base, "wechatauto_keys"))
        return dirs

    def _stable_key_file(self, account: Optional[str] = None) -> Optional[str]:
        dirs = self._stable_key_dirs()
        if not dirs:
            return None
        return os.path.join(dirs[0], (account or self.account) + ".json")

    def _load_key_cache(self, path: str) -> Dict[str, bytes]:
        from . import _keycache
        return _keycache.load_keys(path)

    def _save_keys(self) -> None:
        if not self._keys:
            return
        from . import _keycache
        try:
            _keycache.save_keys(self.keys_file, self._keys)
        except Exception:
            pass
        sf = self._stable_key_file()
        if sf:
            try:
                _keycache.save_keys(sf, self._keys)
            except Exception:
                pass

    WAL_HEADER_SZ = 32   
    WAL_FRAME_SZ = 4120  

    def _auto_diagnose_key_failure(self, rel: str) -> None:
        print("[wechatauto] 密钥诊断: '%s' 无可用密钥" % rel, file=sys.stderr)
        bits = 64 if sys.maxsize > 2**32 else 32
        if bits != 64:
            print("[wechatauto]  >> 当前 Python 是 %d 位，而微信 4.x 是 64 位进程。"
                  "请改用 64 位 Python（python -c \"import struct; print(struct.calcsize('P')*8)\" 应输出 64）"
                  % bits, file=sys.stderr)
        import subprocess as _sp
        try:
            r = _sp.run(
                ["tasklist", "/FI", "IMAGENAME eq Weixin.exe", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, encoding="gbk", errors="replace",
                creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            return
        pids = []
        for line in (r.stdout or "").strip().splitlines():
            parts = line.strip('"').split('","')
            if len(parts) >= 2 and parts[1].isdigit():
                pids.append(int(parts[1]))
        if not pids:
            print("[wechatauto]  >> 未检测到 Weixin.exe 进程，请先登录微信并保持窗口打开",
                  file=sys.stderr)
            return
        perms = []
        for pid in pids:
            h = _k32.OpenProcess(0x0010 | 0x0400, False, pid)
            if not h:
                err = ctypes.get_last_error()
                perms.append((pid, False, err))
            else:
                _k32.CloseHandle(h)
                perms.append((pid, True, 0))
        blocked = [p for p, ok, err in perms if not ok]
        if blocked:
            print("[wechatauto]  >> 部分微信进程无法读取内存 (PID %s，错误码 %s)："
                  "请用管理员身份运行 Python（若微信本身以管理员运行），"
                  "或取消微信的\"以管理员身份运行\"后重新登录"
                  % (", ".join(str(p) for p, _, _ in blocked),
                     ", ".join(str(e) for _, _, e in blocked)),
                  file=sys.stderr)
        accounts = [
            os.path.basename(d)
            for d in _find_account_dirs(self.db_dir)
        ]
        if len(accounts) > 1:
            print("[wechatauto]  >> 检测到多个微信账号目录: %s；当前自动选择: %s。"
                  "若报错，请用 WeChatDB(account=\"当前登录账号\") 显式指定"
                  % (", ".join(sorted(accounts)), self.account),
                  file=sys.stderr)
        print("[wechatauto] 密钥诊断完成，以上为自动检测结果。完整排查请运行 "
              "python -m wechatauto.diagnose_keys", file=sys.stderr)

    def _build_lock_for(self, rel: str) -> threading.Lock:
        reg = getattr(self, "_build_locks", None)
        if reg is None:
            reg = self._build_locks = {}
            self._build_locks_guard = threading.Lock()
        with self._build_locks_guard:
            return reg.setdefault(rel, threading.Lock())

    def _open(self, rel: str) -> sqlite3.Connection:
        with self._build_lock_for(rel):
            return self._open_unlocked(rel)

    def _open_unlocked(self, rel: str) -> sqlite3.Connection:
        if rel not in self._keys:
            self._auto_diagnose_key_failure(rel)
            raise RuntimeError(
                "数据库无可用密钥: %s。请确认微信已登录且保持窗口打开。"
                "常见原因：① 32 位 Python 读不了 64 位微信内存；"
                "② 本脚本权限低于微信（微信以管理员运行时，脚本也要以管理员运行）；"
                "③ 多账号机器选错账号（用 WeChatDB(account=\"当前登录账号\") 指定）。"
                "仍复现请运行 python -m wechatauto.diagnose_keys 并把完整输出发给维护者。"
                "也可删除密钥缓存强制重新提取后重试: %s"
                % (rel, self.keys_file)
            )
        src = self._db_path(rel)
        dst = os.path.join(self.workdir, rel.replace(os.sep, "__"))
        key = self._keys[rel]
        if len(key) == 48:
            try:
                with open(src, "rb") as _f:
                    _p1 = _f.read(PAGE_SZ)
                if _verify_enc_key(key[:32], _p1):
                    key = key[:32]
            except OSError:
                pass
        src_mtime = os.path.getmtime(src)
        src_size = os.path.getsize(src)
        wal_path = self._wal_path(rel)
        wal_mtime = os.path.getmtime(wal_path) if wal_path else 0.0
        wal_size = os.path.getsize(wal_path) if wal_path else 0
        stamp = dst + ".stamp"
        old = None
        if os.path.exists(stamp):
            try:
                with open(stamp, "r") as f:
                    parts = f.read().split(",")
                old = {
                    "ver": int(parts[0]),
                    "mtime": float(parts[1]),
                    "size": int(parts[2]),
                    "wal_mtime": float(parts[3]),
                    "wal_size": int(parts[4]),
                    "applied": int(parts[5]),
                }
                if old["ver"] != STAMP_VERSION:
                    old = None
            except (ValueError, OSError, IndexError):
                old = None
        build = (not old or old["mtime"] != src_mtime or old["size"] != src_size
                 or old["wal_mtime"] != wal_mtime or old["wal_size"] != wal_size)
        tmp = "%s.%d.%x.tmp" % (dst, os.getpid(), threading.get_ident())
        applied = 0
        if build:
            for stale in glob.glob(dst + ".*.tmp*"):
                try:
                    if time.time() - os.path.getmtime(stale) > 600:
                        os.remove(stale)
                except OSError:
                    pass
            best = None
            for attempt in range(1, 5):
                self._decrypt_file(src, tmp, key)
                if self._check_merged(tmp):
                    best = tmp
                    break
                wxlog.debug('主库解密快照校验失败（第 %d/4 次）: %s' % (attempt, rel))
                time.sleep(0.35)
            if best is None:
                if os.path.exists(dst) and self._check_merged(dst):
                    wxlog.warning('主库持续处于撕裂状态，改用上一份可用副本（可能略旧）: %s'
                                  % rel)
                    build = False
                else:
                    raise RuntimeError("数据库解密结果校验失败(微信正在 checkpoint): %s" % rel)
            if build:
                best_applied = 0
                if wal_path and wal_size > self.WAL_HEADER_SZ:
                    merged = tmp + ".wal"
                    ok_wal = False
                    for attempt in (1, 3):
                        try:
                            shutil.copyfile(best, merged)
                            got = self._merge_wal(merged, wal_path, key, 0)
                            if self._check_merged(merged):
                                os.replace(merged, best)
                                best_applied, ok_wal = got, True
                                break
                        except Exception as exc:
                            wxlog.debug('WAL 合并第 %d 次失败：%r' % (attempt, exc))
                        time.sleep(0.3)
                    if not ok_wal:
                        best_applied = -1          
                        wxlog.warning('WAL 合并失败（微信持续写入），改用仅主库快照'
                                      '（可能缺少最近消息）: %s' % rel)
                os.replace(best, dst)
                applied = best_applied
                os.makedirs(os.path.dirname(stamp), exist_ok=True)
                with open(stamp, "w") as f:
                    f.write("%d,%r,%d,%r,%d,%d"
                            % (STAMP_VERSION, src_mtime, src_size, wal_mtime, wal_size, applied))
            build = False
        conn = sqlite3.connect(f"file:{dst}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        conn.text_factory = _sqlite_text_factory
        return conn

    @staticmethod
    def _check_merged(dst: str) -> bool:
        try:
            conn = sqlite3.connect(f"file:{dst}?mode=ro", uri=True)
            try:
                rows = conn.execute("PRAGMA quick_check").fetchall()
            finally:
                conn.close()
            return bool(rows) and all(str(r[0]) == "ok" for r in rows)
        except sqlite3.Error:
            return False

    def _wal_path(self, rel: str) -> Optional[str]:
        wal = self._db_path(rel) + "-wal"
        return wal if os.path.exists(wal) else None

    def _merge_wal(self, dst: str, wal_path: str, key: bytes, from_frame: int) -> int:
        if not os.path.exists(dst):
            return 0
        out = open(dst, "r+b")
        try:
            db_pages = (os.path.getsize(dst) + 4095) // PAGE_SZ
            max_pgno = 0
            last = from_frame
            with open(wal_path, "rb") as wal:
                wal_hdr = wal.read(self.WAL_HEADER_SZ)
                wal_salt = wal_hdr[16:24]
                wal_size = os.path.getsize(wal_path)
                n = (wal_size - self.WAL_HEADER_SZ) // self.WAL_FRAME_SZ
                for i in range(from_frame, n):
                    wal.seek(self.WAL_HEADER_SZ + i * self.WAL_FRAME_SZ)
                    hdr = wal.read(24)
                    page = wal.read(PAGE_SZ)
                    if len(page) < PAGE_SZ:
                        break
                    pgno = struct.unpack(">I", hdr[:4])[0]
                    last = i + 1
                    if hdr[8:16] != wal_salt:
                        continue
                    pt = _decrypt_page(key, page, pgno)
                    if pgno == 1:
                        if len(key) == 48:
                            if len(pt) < PAGE_SZ or pt[16:18] != b"\x01\x01":
                                continue
                        elif pt[:16] != b"SQLite format 3\x00":
                            continue
                    elif pt[0] not in (0, 2, 5, 10, 13):
                        continue
                    out.seek((pgno - 1) * PAGE_SZ)
                    out.write(pt)
                    max_pgno = max(max_pgno, pgno)
            out.flush()
            db_pages = (os.path.getsize(dst) + 4095) // PAGE_SZ
            out.seek(0)
            page1 = out.read(PAGE_SZ)
            hdr_pages = struct.unpack(">I", page1[28:32])[0]
            new_pages = max(hdr_pages, max_pgno, db_pages)
            if new_pages != hdr_pages:
                page1 = page1[:28] + struct.pack(">I", new_pages) + page1[32:]
                out.seek(0)
                out.write(page1)
            out.flush()
        finally:
            out.close()
        return last

    def _decrypt_file(self, src: str, dst: str, key: bytes) -> None:
        size = os.path.getsize(src)
        pages = size // PAGE_SZ + (1 if size % PAGE_SZ else 0)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(src, "rb") as fin, open(dst, "wb") as fout:
            for pgno in range(1, pages + 1):
                page = fin.read(PAGE_SZ)
                if not page:
                    break
                if len(page) < PAGE_SZ:
                    page = page + b"\x00" * (PAGE_SZ - len(page))
                fout.write(_decrypt_page(key, page, pgno))

    def _message_dbs(self) -> List[str]:
        self._refresh_db_files()
        return sorted(
            rel for rel, path, _ in self._db_files
            if re.match(r"^message[\\/]message_\d+\.db$", rel.replace(os.sep, "/"))
        )

    def _refresh_db_files(self) -> None:
        msg_dir = os.path.join(self.account_dir, "db_storage", "message")
        try:
            cur = sorted(
                n for n in os.listdir(msg_dir)
                if n.endswith(".db") and not n.endswith("-wal") and not n.endswith("-shm")
            )
        except OSError:
            return
        prev = sorted(
            os.path.basename(path)
            for rel, path, _ in self._db_files
            if re.match(r"^message[\\/].*\.db$", rel.replace(os.sep, "/"))
        )
        if cur == prev:
            return
        current = self._collect_db_files()
        if current == self._db_files:
            return
        self._db_files = current
        new_rels = [
            rel for rel, path, _ in current
            if rel not in self._keys or not self._key_works(rel)
        ]
        if new_rels:
            try:
                extracted = self.extract_keys()
                self._keys.update(extracted)
                self._save_keys()
            except Exception:
                pass
        self.unkeyed = [
            rel for rel, _, _ in self._db_files if not self._key_works(rel)
        ]

    def _find_msg_tables(self, user: str, conns: List[sqlite3.Connection]) -> List[Tuple[sqlite3.Connection, str]]:
        target = "Msg_" + _md5_hex(user.encode())
        found = []
        for conn in conns:
            row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (target,),
            ).fetchone()
            if row:
                found.append((conn, target))
        return found

    def _invalidate_cache(self) -> None:
        try:
            names = os.listdir(self.workdir)
        except OSError:
            return
        removed = 0
        for n in names:
            if n.endswith(".db") or n.endswith(".stamp") or n.endswith(".tmp"):
                try:
                    os.remove(os.path.join(self.workdir, n))
                    removed += 1
                except OSError:
                    pass
        if removed:
            sys.stderr.write("[wechatauto] 已清 %d 个缓存文件等待重建\n" % removed)

    def _msg_conns(self, user: str, _retry: bool = True) -> List[Tuple[sqlite3.Connection, str]]:
        conns = []
        try:
            conns = [self._open(rel) for rel in self._message_dbs()]
            found = self._find_msg_tables(user, conns)
        except sqlite3.DatabaseError as exc:
            for c in conns:
                c.close()
            if _retry and _is_malformed(exc):
                sys.stderr.write("[wechatauto] 消息库损坏(%s)，清缓存重建并重试\n" % exc)
                self._invalidate_cache()
                return self._msg_conns(user, _retry=False)
            raise
        except Exception:
            for c in conns:
                c.close()
            raise
        if not found:
            for c in conns:
                c.close()
            return []
        keep = {id(c) for c, _ in found}
        for c in conns:
            if id(c) not in keep:
                c.close()
        return found

    def _run_msg_query(self, user: str, build):
        for attempt in (0, 1):
            found = self._msg_conns(user)
            if not found:
                return None
            try:
                return build(found)
            except sqlite3.DatabaseError as exc:
                if attempt or not _is_malformed(exc):
                    raise
                sys.stderr.write(
                    "[wechatauto] 查询到库损坏(%s)，清缓存重建并重试\n" % exc
                )
                self._invalidate_cache()
            finally:
                closed = set()
                for conn, _ in found:
                    if id(conn) not in closed:
                        closed.add(id(conn))
                        conn.close()
        return None

    _MSG_ORDER_DESC = "ORDER BY sort_seq DESC, local_id ASC"
    _MSG_ORDER_ASC = "ORDER BY sort_seq ASC, local_id ASC"

    def _warn_once(self, key, msg, *a):
        warned = getattr(self, "_warned_keys", None)
        if warned is None:
            warned = self._warned_keys = set()
        if key in warned or len(warned) >= 500:
            return
        warned.add(key)
        wxlog.warning(msg, *a)

    def _shard_label(self, conn: sqlite3.Connection) -> str:
        try:
            row = conn.execute("PRAGMA database_list").fetchone()
        except sqlite3.Error:
            return ""
        return os.path.basename(row[2] or "") if row and row[2] else ""

    def _name2id_map(self, conn: sqlite3.Connection) -> Dict[int, str]:
        try:
            return {int(rid): (u or "") for rid, u in conn.execute(
                "SELECT rowid, user_name FROM Name2Id")}
        except sqlite3.Error:
            return {}

    def _shard_maps(self, tables) -> Dict[str, Dict[int, str]]:
        out: Dict[str, Dict[int, str]] = {}
        for conn, _ in tables:
            lab = self._shard_label(conn)
            if lab and lab not in out:
                out[lab] = self._name2id_map(conn)
        return out

    def sender_username(self, shard: str, sender_id) -> str:
        if not shard or sender_id in (None, ""):
            return ""
        try:
            sid = int(sender_id)
        except (TypeError, ValueError):
            return ""
        for rel in self._message_dbs():
            if rel.replace(os.sep, "__") != shard:
                continue
            conn = self._open(rel)
            try:
                return self._name2id_map(conn).get(sid, "")
            finally:
                conn.close()
        return ""

    def _shard_rows(self, tables, sql_ext, params=(), order_ext="", per_shard_limit=None):
        limit_sql = ""
        if per_shard_limit is not None:
            limit_sql = " LIMIT %d" % max(0, int(per_shard_limit))
        rows = []
        for conn, table in tables:
            shard = self._shard_label(conn)
            try:
                rows += conn.execute(
                    "SELECT local_id, local_type, real_sender_id, create_time, "
                    "message_content, source, packed_info_data, compress_content, "
                    "server_id, sort_seq, ? AS shard FROM %s %s %s%s" % (
                        table, sql_ext, order_ext, limit_sql),
                    (shard,) + tuple(params),
                ).fetchall()
            except sqlite3.DatabaseError as exc:
                if _is_malformed(exc):
                    raise
                self._warn_once(("shard", shard, type(exc).__name__),
                                "分片 %s 读取失败(%s: %s)，本轮结果不含该分片",
                                shard or "?", type(exc).__name__, str(exc)[:120])
                continue
        return rows

    def get_messages(self, user: str, limit: int = 20, offset: int = 0) -> List[dict]:
        limit = int(limit)
        offset = int(offset)
        if limit <= 0 or offset < 0:
            return []
        cap = limit + offset
        got = self._run_msg_query(
            user,
            lambda tables: (
                self._shard_rows(
                    tables, "", order_ext=self._MSG_ORDER_DESC, per_shard_limit=cap),
                self._shard_maps(tables),
            ),
        )
        if not got:
            return []
        rows, maps = got
        if not rows:
            return []
        rows.sort(key=lambda r: r["sort_seq"], reverse=True)
        return [self._msg_row_to_dict(r, maps) for r in rows[offset:offset + limit]]

    def get_voice_rows(self, user: str, limit: int = 500,
                       local_id: Optional[int] = None) -> List[dict]:
        want = max(1, int(limit))
        sql_ext = "WHERE local_type=34" + (" AND local_id=?" if local_id else "")
        params = (local_id,) if local_id else ()
        cols = ("local_id, server_id, real_sender_id, create_time, sort_seq")

        def _run(tables):
            out = []
            for conn, table in tables:
                shard = self._shard_label(conn)
                order = " ORDER BY sort_seq DESC, local_id DESC LIMIT %d" % want
                try:
                    out += [dict(r, shard=shard) for r in conn.execute(
                        "SELECT %s, download_status FROM %s %s%s"
                        % (cols, table, sql_ext, order), params)]
                except sqlite3.Error as exc:
                    if _is_malformed(exc):
                        raise
                    try:
                        out += [dict(r, download_status=None, shard=shard)
                                for r in conn.execute(
                            "SELECT %s FROM %s %s%s"
                            % (cols, table, sql_ext, order), params)]
                    except sqlite3.Error as exc2:
                        if _is_malformed(exc2):
                            raise
                        self._warn_once(("voice", shard, type(exc2).__name__),
                                        "分片 %s 语音行读取失败(%s: %s)，本轮结果不含该分片",
                                        shard or "?", type(exc2).__name__, str(exc2)[:120])
                        continue
            return out

        rows = self._run_msg_query(user, _run)
        if not rows:
            return []
        rows.sort(key=lambda r: r.get("sort_seq") or 0, reverse=True)
        return rows[:want]

    def get_image_rows(self, user: str, limit: int = 300) -> List[dict]:
        want = max(1, int(limit))
        cols = ("local_id, server_id, real_sender_id, create_time, sort_seq, "
                "packed_info_data, message_content")

        def _run(tables):
            out = []
            for conn, table in tables:
                shard = self._shard_label(conn)
                try:
                    out += [dict(r, shard=shard) for r in conn.execute(
                        "SELECT %s FROM %s WHERE local_type=3 "
                        "ORDER BY sort_seq DESC, local_id DESC LIMIT %d"
                        % (cols, table, want))]
                except sqlite3.Error as exc:
                    if _is_malformed(exc):
                        raise
                    self._warn_once(("image", shard, type(exc).__name__),
                                    "分片 %s 图片行读取失败(%s: %s)，本轮结果不含该分片",
                                    shard or "?", type(exc).__name__, str(exc)[:120])
                    continue
            return out

        rows = self._run_msg_query(user, _run)
        if not rows:
            return []
        rows.sort(key=lambda r: r.get("sort_seq") or 0, reverse=True)
        out = []
        for r in rows[:want]:
            out.append({"local_id": r.get("local_id"),
                        "server_id": r.get("server_id"),
                        "sender_id": r.get("real_sender_id"),
                        "create_time": r.get("create_time"),
                        "sort_seq": r.get("sort_seq"),
                        "packed_info": r.get("packed_info_data"),
                        "content": r.get("message_content"),
                        "shard": r.get("shard", ""),
                        "type": "图片"})
        return out

    def get_message_rows_for_media(self, user: str, local_id: int) -> List[dict]:
        row = self._run_msg_query(
            user,
            lambda tables: self._shard_rows(
                tables, "WHERE local_id=?",
                (local_id,),
            ),
        )
        if not row:
            return []
        row.sort(key=lambda r: r["sort_seq"], reverse=True)
        out = []
        for r in row:
            out.append({
                "local_id": r["local_id"],
                "local_type": r["local_type"],
                "server_id": r["server_id"],
                "sender_id": r["real_sender_id"],
                "create_time": r["create_time"],
                "content": r["message_content"],
                "source": r["source"],
                "packed_info": r["packed_info_data"],
                "compress_content": r["compress_content"],
                "sort_seq": r["sort_seq"],
                "shard": _row_get(r, "shard", ""),
            })
        return out

    def get_message_row(self, user: str, local_id: int,
                        local_type: Optional[int] = None,
                        shard: Optional[str] = None) -> Optional[dict]:
        sql = "WHERE local_id=?"
        params = [local_id]
        if local_type is not None:
            sql += " AND local_type=?"
            params.append(local_type)

        def _build(tables):
            if shard:
                tables = [t for t in tables if self._shard_label(t[0]) == shard]
            return (self._shard_rows(tables, sql, tuple(params)),
                    self._shard_maps(tables))

        got = self._run_msg_query(user, _build)
        row = got[0] if got else None
        maps = got[1] if got else {}
        if not row:
            if shard:
                self._warn_once(("shard-miss", user, local_id, shard),
                                "按 shard=%s 定位 local_id=%s 没命中（会话 %s）："
                                "分片名写错或该分片没这条消息", shard, local_id, user)
            return None
        if len(row) > 1:
            self._warn_once(("amb", user, local_id),
                            "local_id=%s（会话 %s）在 %d 个分片都有：%s —— 取 sort_seq "
                            "最新的一条，可能不是你要的那条；要精确请带 shard=",
                            local_id, user, len(row),
                            ",".join(sorted({_row_get(r, "shard", "") or "?" for r in row})))
        row.sort(key=lambda r: r["sort_seq"], reverse=True)
        row = row[0]
        sender_id = row["real_sender_id"]
        sender_username = ""
        if sender_id:
            try:
                sender_username = ((maps or {}).get(
                    _row_get(row, "shard", "") or {}) or {}).get(int(sender_id), "") or ""
            except (TypeError, ValueError):
                sender_username = ""
        return {
            "local_id": row["local_id"],
            "local_type": row["local_type"],
            "server_id": row["server_id"],
            "sender_id": sender_id,
            "sender_username": sender_username,
            "create_time": row["create_time"],
            "content": row["message_content"],
            "source": row["source"],
            "packed_info": row["packed_info_data"],
            "compress_content": row["compress_content"],
            "sort_seq": row["sort_seq"],
            "shard": _row_get(row, "shard", ""),
        }

    def _find_media_rows(self, user: str, types: set) -> List[int]:
        placeholders = ",".join("?" * len(types))
        rows = self._run_msg_query(
            user,
            lambda tables: self._shard_rows(
                tables,
                "WHERE local_type IN (%s)" % placeholders,
                tuple(sorted(types)),
            ),
        )
        if not rows:
            return []
        rows.sort(key=lambda r: r["sort_seq"], reverse=True)
        return [r["local_id"] for r in rows]

    def get_new_messages(self, user: str, since_seq: int = 0, limit: int = 200) -> List[dict]:
        want = max(0, int(limit))
        got = self._run_msg_query(
            user,
            lambda tables: (
                self._shard_rows(
                    tables, "WHERE sort_seq > ?",
                    (since_seq,),
                    order_ext=self._MSG_ORDER_ASC, per_shard_limit=want),
                self._shard_maps(tables),
            ),
        )
        if not got:
            return []
        rows, maps = got
        if not rows:
            return []
        rows.sort(key=lambda r: r["sort_seq"])
        return [self._msg_row_to_dict(r, maps) for r in rows[:want]]

    def _msg_row_to_dict(self, r, maps: Optional[Dict[str, Dict[int, str]]] = None) -> dict:
        content = r["message_content"]
        mtype = WeChatDB._msg_type_name(r["local_type"])
        if isinstance(content, bytes):
            content = WeChatDB._friendly_content(content, mtype)
        placeholder = "[%s]" % mtype
        if isinstance(content, str) and not content.strip():
            content = placeholder   
        if content == placeholder:
            try:
                cc = r["compress_content"]
            except (KeyError, IndexError):
                cc = None
            if isinstance(cc, bytes) and cc:
                cc_text = WeChatDB._friendly_content(cc, mtype)
                if cc_text != placeholder:
                    content = cc_text
        sender_id = r["real_sender_id"]
        sender_username = ""
        if sender_id:
            try:
                mp = (maps or {}).get(_row_get(r, "shard", "") or {}) or {}
                sender_username = mp.get(int(sender_id), "") or ""
            except (TypeError, ValueError):
                sender_username = ""
        return {
            "local_id": r["local_id"],
            "type": mtype,
            "sender_id": sender_id,
            "sender_username": sender_username,
            "create_time": r["create_time"],
            "content": content,
            "sort_seq": r["sort_seq"],
            "shard": _row_get(r, "shard", ""),
        }

    @staticmethod
    def _friendly_content(content: bytes, mtype) -> str:
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            if content[:4] == b"\x28\xb5\x2f\xfd":
                zstd = _get_zstd_module()
                if zstd is not None:
                    text = _zstd_decompress(zstd, content)
                    if text:
                        return text
                text = _extract_text_from_blob(content)
                if text:
                    return text
            if mtype == "图片":
                md5 = re.search(rb'md5="([0-9a-fA-F]{32})"', content)
                if md5:
                    return "[图片 md5=%s]" % md5.group(1).decode()
            return "[%s]" % mtype
        cleaned = text.strip()
        if cleaned:
            if b"\x01\x00" in content:
                parts = cleaned.split("\x01")
                cleaned = parts[0].strip()
            return cleaned if cleaned else "[%s]" % mtype
        return "[%s]" % mtype

    def get_sessions(self, limit: int = 100) -> List[dict]:
        sessions = []
        for rel, path, _ in self._db_files:
            if os.path.basename(path) != "session.db":
                continue
            conn = self._open(rel)
            try:
                rows = conn.execute(
                    "SELECT username, unread_count, summary, last_timestamp, "
                    "last_msg_sender, last_sender_display_name "
                    "FROM SessionTable WHERE is_hidden=0 "
                    "ORDER BY sort_timestamp DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            finally:
                conn.close()
            for r in rows:
                sessions.append({
                    "username": r["username"],
                    "unread": r["unread_count"],
                    "summary": r["summary"],
                    "last_time": r["last_timestamp"],
                    "last_sender": r["last_sender_display_name"] or r["last_msg_sender"],
                })
            break
        return sessions

    def search_contact(self, keyword: str) -> List[dict]:
        results = []
        for rel, path, _ in self._db_files:
            if os.path.basename(path) != "contact.db":
                continue
            conn = self._open(rel)
            try:
                rows = conn.execute(
                    "SELECT username, nick_name, remark FROM contact "
                    "WHERE nick_name LIKE ? OR remark LIKE ? OR username LIKE ? "
                    "OR alias LIKE ? LIMIT 50",
                    ("%" + keyword + "%",) * 4,
                ).fetchall()
            finally:
                conn.close()
            for r in rows:
                results.append({
                    "username": r["username"],
                    "nick_name": r["nick_name"],
                    "remark": r["remark"],
                })
            break
        return results

    def get_nickname(self, user: str) -> str:
        for rel, path, _ in self._db_files:
            if os.path.basename(path) != "contact.db":
                continue
            conn = self._open(rel)
            try:
                row = conn.execute(
                    "SELECT nick_name, remark FROM contact WHERE username=? LIMIT 1",
                    (user,),
                ).fetchone()
            finally:
                conn.close()
            if row:
                return row["remark"] or row["nick_name"] or user
            break
        return user

    def username_by_nickname(self, nickname: str) -> Optional[str]:
        nickname = (nickname or '').strip()
        if not nickname:
            return None
        conn = self._contact_conn()
        if not conn:
            return None
        try:
            rows = conn.execute(
                "SELECT username, nick_name, remark FROM contact "
                "WHERE remark=? OR nick_name=?",
                (nickname, nickname),
            ).fetchall()
        finally:
            conn.close()
        for row in rows:
            disp = row["remark"] or row["nick_name"]
            if disp == nickname:
                return row["username"]
        return None

    def _contact_conn(self) -> Optional[sqlite3.Connection]:
        for rel, path, _ in self._db_files:
            if os.path.basename(path) != "contact.db":
                continue
            try:
                return self._open(rel)
            except Exception:
                return None
        return None

    def list_labels(self) -> List[dict]:
        conn = self._contact_conn()
        if conn is None:
            return []
        try:
            rows = conn.execute(
                "SELECT label_id_, label_name_, sort_order_ FROM contact_label "
                "ORDER BY sort_order_, label_id_").fetchall()
        except Exception:
            return []
        finally:
            try:
                conn.close()
            except Exception:
                pass
        out = []
        for r in rows:
            try:
                out.append({
                    "label_id": r["label_id_"],
                    "name": r["label_name_"] or "",
                    "sort_order": r["sort_order_"],
                })
            except Exception:
                continue
        return out

    def label_names(self) -> List[str]:
        return [x["name"] for x in self.list_labels() if x.get("name")]

    def get_groups(self) -> List[dict]:
        conn = self._contact_conn()
        if not conn:
            return []
        try:
            rooms = conn.execute(
                "SELECT id, username, owner FROM chat_room"
            ).fetchall()
            room_by_id = {r["id"]: r for r in rooms}
            if not room_by_id:
                return []
            placeholders = ",".join("?" * len(room_by_id))
            members = conn.execute(
                "SELECT room_id, member_id FROM chatroom_member "
                "WHERE room_id IN (%s)" % placeholders,
                tuple(room_by_id.keys()),
            ).fetchall()
            member_ids = sorted({m["member_id"] for m in members})
            contact = {}
            if member_ids:
                mp = ",".join("?" * len(member_ids))
                rows = conn.execute(
                    "SELECT id, username, nick_name, remark FROM contact "
                    "WHERE id IN (%s)" % mp, tuple(member_ids),
                ).fetchall()
                contact = {r["id"]: r for r in rows}
            room_names = {}
            for r in conn.execute(
                    "SELECT username, nick_name FROM contact "
                    "WHERE username LIKE '%@chatroom'").fetchall():
                room_names[r["username"]] = r["nick_name"] or r["username"]
        finally:
            conn.close()
        groups = []
        for rid, room in room_by_id.items():
            ms = []
            for m in members:
                if m["room_id"] != rid:
                    continue
                c = contact.get(m["member_id"])
                if c is None:
                    continue
                ms.append({
                    "username": c["username"],
                    "nick_name": c["nick_name"],
                    "remark": c["remark"],
                    "is_owner": c["username"] == room["owner"],
                })
            groups.append({
                "username": room["username"],
                "name": room_names.get(room["username"], room["username"]),
                "owner": room["owner"],
                "member_count": len(ms),
                "members": ms,
            })
        return groups

    def group_name_to_id(self, name: str) -> Optional[str]:
        conn = self._contact_conn()
        if not conn:
            return None
        try:
            rows = conn.execute(
                "SELECT username, nick_name FROM contact "
                "WHERE username LIKE '%@chatroom'").fetchall()
        finally:
            conn.close()
        exact = None
        fuzzy = []
        for r in rows:
            nm = r["nick_name"] or r["username"]
            if nm == name:
                exact = r["username"]
            elif name and name in nm:
                fuzzy.append(r["username"])
            elif nm == r["username"] and name in nm:  
                fuzzy.append(r["username"])
        return exact or (fuzzy[0] if fuzzy else None)

    def group_id_to_name(self, chatroom_wxid: str) -> Optional[str]:
        conn = self._contact_conn()
        if not conn:
            return None
        try:
            r = conn.execute(
                "SELECT nick_name, username FROM contact "
                "WHERE username=? LIMIT 1", (chatroom_wxid,),
            ).fetchone()
        finally:
            conn.close()
        if not r:
            return None
        return r["nick_name"] or r["username"]

    def get_group_members(self, chatroom_wxid: str) -> List[dict]:
        conn = self._contact_conn()
        if not conn:
            return []
        try:
            room = conn.execute(
                "SELECT id, owner FROM chat_room WHERE username=? LIMIT 1",
                (chatroom_wxid,),
            ).fetchone()
            if not room:
                return []
            rows = conn.execute(
                "SELECT m.member_id, c.username, c.nick_name, c.remark "
                "FROM chatroom_member m "
                "LEFT JOIN contact c ON c.id = m.member_id "
                "WHERE m.room_id=? AND c.username IS NOT NULL",
                (room["id"],),
            ).fetchall()
        finally:
            conn.close()
        members = []
        for r in rows:
            members.append({
                "username": r["username"],
                "nick_name": r["nick_name"],
                "remark": r["remark"],
                "is_owner": r["username"] == room["owner"],
            })
        members.sort(key=lambda x: x["username"])
        return members

    def get_group_member_watcher(self, chatroom_wxid: str) -> "GroupMemberWatcher":
        return GroupMemberWatcher(self, chatroom_wxid)

    def _build_md5_index(self) -> Dict[str, str]:
        idx: Dict[str, str] = {}
        for rel, path, _ in self._db_files:
            base = os.path.basename(path)
            if base not in ("contact.db", "session.db"):
                continue
            conn = self._open(rel)
            try:
                if base == "contact.db":
                    rows = conn.execute("SELECT username FROM contact")
                else:
                    rows = conn.execute("SELECT username FROM SessionTable")
                for (u,) in rows:
                    if u:
                        idx.setdefault(_md5_hex(u.encode()), u)
            finally:
                conn.close()
        return idx

    def _nickname_index(self) -> Dict[str, str]:
        idx = {}
        for rel, path, _ in self._db_files:
            if os.path.basename(path) != "contact.db":
                continue
            conn = self._open(rel)
            try:
                for u, n, r in conn.execute(
                    "SELECT username, nick_name, remark FROM contact"
                ):
                    idx[u] = r or n or u
            finally:
                conn.close()
            break
        return idx

    def nickname_map(self, refresh: bool = False) -> Dict[str, str]:
        if refresh or getattr(self, '_nick_cache', None) is None:
            self._nick_cache = self._nickname_index()
        return self._nick_cache

    def _resolve_sender(self, sender_id, maps, shard, nicks, self_nick,
                        own_wxid: str = "") -> str:
        if not sender_id:
            return ""
        try:
            sid = int(sender_id)
        except (TypeError, ValueError):
            return ""
        who = ((maps or {}).get(shard) or {}).get(sid, "") or ""
        if not who:
            return ""
        if own_wxid and who == own_wxid:
            return self_nick
        return nicks.get(who, who)

    @staticmethod
    def _msg_type_name(t: int):
        if t in MSG_TYPE_NAMES:
            return MSG_TYPE_NAMES[t]
        if isinstance(t, int) and t > 0xFFFF:
            base = t & 0xFFFFFFFF
            if base in MSG_TYPE_NAMES:
                return MSG_TYPE_NAMES[base]
            if (base & 0xFF) in MSG_TYPE_NAMES:
                return MSG_TYPE_NAMES[base & 0xFF]
        return t

    def _export_row(self, r, mtype_names) -> dict:
        content = r["message_content"]
        mtype = mtype_names.get(r["local_type"], self._msg_type_name(r["local_type"]))
        md5 = None
        if isinstance(content, bytes):
            content = self._friendly_content(content, mtype)
        pi = r["packed_info_data"]
        if pi:
            try:
                md5 = re.search(rb"([0-9a-fA-F]{32})", pi)
                md5 = md5.group(1).decode().lower() if md5 else None
            except TypeError:
                md5 = None
        return {
            "local_id": r["local_id"],
            "type": mtype,
            "type_code": r["local_type"],
            "sender_id": r["real_sender_id"],
            "create_time": r["create_time"],
            "content": content,
            "server_id": r["server_id"],
            "md5": md5,
            "sort_seq": r["sort_seq"],
        }

    def list_message_chats(self) -> List[dict]:
        tables: Dict[str, int] = {}
        for rel in self._message_dbs():
            conn = self._open(rel)
            try:
                rows = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'"
                )
                for t in rows:
                    key = t[0][4:]
                    try:
                        cnt = conn.execute(
                            "SELECT count(*) FROM %s" % t[0]
                        ).fetchone()[0]
                        tables[key] = tables.get(key, 0) + cnt
                    except sqlite3.DatabaseError:
                        continue
            finally:
                conn.close()
        idx = self._build_md5_index()
        nicks = self._nickname_index()
        out = []
        for md5, cnt in tables.items():
            user = idx.get(md5, md5)
            out.append({
                "md5": md5,
                "username": user,
                "name": nicks.get(user, user),
                "message_count": cnt,
            })
        out.sort(key=lambda x: -x["message_count"])
        return out

    def export_history(
        self,
        out_path: str,
        fmt: str = "json",
        users: Optional[List[str]] = None,
        limit_per_chat: Optional[int] = None,
        progress: Optional[callable] = None,
    ) -> dict:
        if fmt not in ("json", "sqlite"):
            raise ValueError("fmt 仅支持 json/sqlite")
        idx = self._build_md5_index()
        nicks = self._nickname_index()
        self_info = self.get_self_info()
        target_md5s = None
        if users:
            target_md5s = {
                u if re.fullmatch(r"[0-9a-f]{32}", u) else _md5_hex(u.encode())
                for u in users
            }

        buckets: Dict[str, list] = {}
        all_conns: List[sqlite3.Connection] = []
        for rel in self._message_dbs():
            conn = self._open(rel)
            all_conns.append(conn)
            tabs = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'"
            ).fetchall()
            for (t,) in tabs:
                md5 = t[4:]
                if target_md5s is not None and md5 not in target_md5s:
                    continue
                buckets.setdefault(md5, []).append((conn, t))
        try:
            total = 0
            chat_info = []
            order = sorted(buckets.keys())
            for i, md5 in enumerate(order):
                user = idx.get(md5, md5)
                name = nicks.get(user, user)
                if progress:
                    progress(i, len(order), name)
                rows = []
                maps = {}
                for conn, table in buckets[md5]:
                    try:
                        lab = self._shard_label(conn)
                        maps.setdefault(lab, self._name2id_map(conn))
                        rows += conn.execute(
                            "SELECT local_id, local_type, server_id, real_sender_id, "
                            "create_time, message_content, packed_info_data, sort_seq, "
                            "? AS shard FROM %s" % table, (lab,)
                        ).fetchall()
                    except sqlite3.DatabaseError:
                        continue
                if not rows:
                    continue
                rows.sort(key=lambda r: (r["sort_seq"], r["local_id"]))
                if limit_per_chat:
                    rows = rows[-limit_per_chat:]
                own_wxid = self.wxid or ""
                msgs = [
                    dict(
                        self._export_row(r, MSG_TYPE_NAMES),
                        sender_name=self._resolve_sender(
                            r["real_sender_id"], maps, _row_get(r, "shard", ""),
                            nicks, self_info.get("nick_name", "我"), own_wxid,
                        ),
                    )
                    for r in rows
                ]
                total += len(msgs)
                chat_info.append({
                    "md5": md5,
                    "username": user,
                    "name": name,
                    "messages": msgs,
                })
            if fmt == "json":
                payload = {
                    "wxid": self.wxid,
                    "nick_name": self_info.get("nick_name", ""),
                    "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "chats": [],
                    "messages": [],
                }
                for c in chat_info:
                    payload["chats"].append({
                        "md5": c["md5"],
                        "username": c["username"],
                        "name": c["name"],
                        "message_count": len(c["messages"]),
                    })
                    for m in c["messages"]:
                        payload["messages"].append(
                            dict(m, chat=c["username"])
                        )
                with open(out_path, "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False, indent=1)
            else:
                conn = sqlite3.connect(out_path)
                try:
                    conn.execute(
                        "CREATE TABLE chats(md5 TEXT PRIMARY KEY, username TEXT, "
                        "name TEXT, message_count INT)"
                    )
                    conn.execute(
                        "CREATE TABLE messages(username TEXT, local_id INT, "
                        "type TEXT, type_code INT, sender_id TEXT, sender_name TEXT, "
                        "create_time INT, content TEXT, server_id INT, md5 TEXT, "
                        "sort_seq INT)"
                    )
                    for c in chat_info:
                        conn.execute(
                            "INSERT INTO chats VALUES(?,?,?,?)",
                            (c["md5"], c["username"], c["name"], len(c["messages"])),
                        )
                        conn.executemany(
                            "INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                            [(
                                c["username"], m["local_id"], m["type"], m["type_code"],
                                str(m["sender_id"]), m["sender_name"], m["create_time"],
                                m["content"], m["server_id"], m["md5"], m["sort_seq"],
                            ) for m in c["messages"]],
                        )
                    conn.commit()
                finally:
                    conn.close()
            return {"chats": len(chat_info), "messages": total, "out": out_path}
        finally:
            for conn in all_conns:
                try:
                    conn.close()
                except Exception:
                    pass


def list_accounts(db_dir: Optional[str] = None) -> List[dict]:
    db_dir = db_dir or auto_detect_db_dir()
    if not db_dir:
        return []
    out = []
    for d in _find_account_dirs(db_dir):
        recent = max(
            (
                os.path.getmtime(os.path.join(root, f))
                for root, _, files in os.walk(os.path.join(d, "db_storage"))
                for f in files
                if f.endswith(".db") and not f.endswith("-wal")
            ),
            default=0,
        )
        account = os.path.basename(d)
        out.append({
            "account": account,
            "wxid": re.sub(r"_\w{4}$", "", account),
            "path": d,
            "last_activity": recent,
        })
    out.sort(key=lambda x: -x["last_activity"])
    return out


class GroupMemberWatcher:

    def __init__(self, db: "WeChatDB", chatroom_wxid: str):
        self.db = db
        self.chatroom_wxid = chatroom_wxid
        self._baseline = None  

    def _current(self) -> set:
        return {m["username"] for m in self.db.get_group_members(self.chatroom_wxid)}

    def capture(self) -> set:
        self._baseline = self._current()
        return set(self._baseline)

    @property
    def members(self) -> List[dict]:
        return self.db.get_group_members(self.chatroom_wxid)

    def poll(self) -> dict:
        cur = self._current()
        if self._baseline is None:
            self._baseline = cur
            return {"joined": [], "left": []}
        joined = sorted(cur - self._baseline)
        left = sorted(self._baseline - cur)
        return {"joined": joined, "left": left}


_LISTENER_STOP = object()


class Listener:

    def __init__(self, db: "WeChatDB", interval: float = 1.0,
                 watermark: Optional[Dict[str, int]] = None,
                 watermark_file: Optional[str] = None,
                 max_retries: int = 3, retry_delay: float = 1.0,
                 persist_interval: float = 1.0):
        self.db = db
        self.interval = interval
        self.max_retries = max(0, int(max_retries))
        self.retry_delay = max(0.0, float(retry_delay))
        self.persist_interval = max(0.0, float(persist_interval))
        if watermark_file is None:
            try:
                watermark_file = os.path.join(db.workdir, "listener_watermark.json")
            except Exception:
                watermark_file = ""
        self.watermark_file = watermark_file or ""
        self._watermark: Dict[str, int] = dict(watermark or {})
        if self.watermark_file:
            self._load_watermark()
        self._callbacks: Dict[str, List[callable]] = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._worker_queues: Dict[str, queue.Queue] = {}
        self._worker_threads: Dict[str, threading.Thread] = {}
        self._workers_lock = threading.Lock()
        self._inflight: Dict[str, int] = {}
        self._wm_lock = threading.Lock()
        self._last_persist = 0.0

    def _load_watermark(self) -> None:
        path = self.watermark_file
        if not path or not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return
        if not isinstance(data, dict):
            return
        for k, v in data.items():
            try:
                v = int(v)
            except (TypeError, ValueError):
                continue
            if v > self._watermark.get(k, 0):
                self._watermark[k] = v

    def save_watermark(self, force: bool = False) -> None:
        path = self.watermark_file
        if not path:
            return
        now = time.time()
        if not force and now - self._last_persist < self.persist_interval:
            return
        with self._wm_lock:
            payload = dict(self._watermark)
            self._last_persist = now
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=0)
            os.replace(tmp, path)
        except OSError:
            pass

    def _commit_watermark(self, user: str, seq: Optional[int]) -> None:
        if seq is None:
            return
        with self._wm_lock:
            if int(seq) <= self._watermark.get(user, 0):
                return
            self._watermark[user] = int(seq)
        self.save_watermark()

    def add_listener(self, user: str, callback: callable) -> None:
        self._callbacks.setdefault(user, []).append(callback)
        if user not in self._watermark:
            msgs = self.db.get_messages(user, limit=1)
            self._watermark[user] = msgs[0]["sort_seq"] if msgs else 0

    def remove_listener(self, user: str, callback: callable) -> None:
        try:
            self._callbacks[user].remove(callback)
        except (KeyError, ValueError):
            pass

    def add_all(self, callback: callable, discover: bool = True) -> None:
        self._all_callback = callback
        self._discover_new = discover
        for s in self.db.get_sessions(limit=500):
            self._add_global(s["username"])

    def _add_global(self, user: str) -> None:
        cb = self._all_callback
        if cb is None:
            return
        existing = self._callbacks.get(user)
        if existing is not None and cb in existing:
            return
        self.add_listener(user, cb)

    @property
    def watermark(self) -> Dict[str, int]:
        return dict(self._watermark)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="wxdb-listener", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        with self._workers_lock:
            queues = list(self._worker_queues.values())
            threads = list(self._worker_threads.values())
        for q in queues:
            q.put(_LISTENER_STOP)
        for t in threads:
            t.join(timeout=5)
        self.save_watermark(force=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._poll_once()
            except Exception as exc:  
                sys.stderr.write("listener poll error: %r\n" % exc)
            self._stop.wait(self.interval)

    def _poll_once(self) -> None:
        if getattr(self, '_discover_new', False) and getattr(self, '_all_callback', None):
            try:
                for s in self.db.get_sessions(limit=500):
                    self._add_global(s["username"])
            except Exception:
                pass
        for user, callbacks in list(self._callbacks.items()):
            since = max(self._watermark.get(user, 0), self._inflight.get(user, 0))
            msgs = self.db.get_new_messages(user, since_seq=since)
            if not msgs:
                continue
            last_seq = msgs[-1]["sort_seq"]
            with self._wm_lock:
                if last_seq > self._inflight.get(user, 0):
                    self._inflight[user] = last_seq
            if not callbacks:
                self._commit_watermark(user, last_seq)
                continue
            self._dispatch(user, msgs)

    def _dispatch(self, user: str, msgs: List[dict]) -> None:
        with self._workers_lock:
            q = self._worker_queues.get(user)
            if q is None:
                q = queue.Queue()
                self._worker_queues[user] = q
                t = threading.Thread(target=self._worker_run, args=(user,),
                                     name="wxmsg-%s" % user, daemon=True)
                self._worker_threads[user] = t
                t.start()
        cbs = tuple(self._callbacks.get(user, ()))
        for m in msgs:
            m["username"] = user
            q.put((m, cbs))

    def _worker_run(self, user: str) -> None:
        q = self._worker_queues.get(user)
        if q is None:
            return
        while True:
            task = q.get()
            if task is _LISTENER_STOP:
                break
            try:
                m, cbs = task
                ok = self._run_callbacks(cbs, m)
                if not ok:
                    sys.stderr.write(
                        "listener message dropped after %d attempts: "
                        "user=%s seq=%s\n"
                        % (self.max_retries + 1, user, m.get("sort_seq"))
                    )
                self._commit_watermark(user, m.get("sort_seq"))
            except Exception as exc:  
                sys.stderr.write("listener worker error: %r\n" % exc)

    def _run_callbacks(self, cbs, m: dict) -> bool:
        for attempt in range(self.max_retries + 1):
            try:
                for cb in cbs:
                    cb(m, self)
                return True
            except Exception as exc:
                if attempt >= self.max_retries:
                    sys.stderr.write(
                        "listener callback error after %d attempts: %r\n"
                        % (attempt + 1, exc)
                    )
                    return False
                time.sleep(self.retry_delay)
        return False


def _extract_path_from_config(content: str) -> Optional[str]:
    content = (content or "").strip().lstrip("\ufeff")
    if not content:
        return None
    try:
        obj = json.loads(content)
        if isinstance(obj, dict):
            for key in ("dataDir", "data_dir", "fileSavePath", "savePath",
                        "path", "defaultFileSavePath"):
                v = obj.get(key)
                if isinstance(v, str) and v.strip():
                    return v.strip()
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, str) and re.match(r"^[A-Za-z]:[\\/]", item):
                    return item
    except Exception:
        pass
    if re.match(r"^[A-Za-z]:[\\/]", content):
        return content
    m = re.search(r"[A-Za-z]:[\\/][^\s\x00-\x1f\"']+", content)
    if m:
        return _abs_root(m.group(0))        
    return None


def _config_candidates() -> List[str]:
    out = []
    for env in ("APPDATA", "LOCALAPPDATA"):
        base = os.environ.get(env, "")
        if base:
            out.extend([
                os.path.join(base, "Tencent", "xwechat"),
                os.path.join(base, "Tencent", "xwechat", "config"),
                os.path.join(base, "Tencent", "WeChat"),
            ])
    return out


def _registry_data_dirs() -> List[str]:
    import winreg
    dirs = []
    for hive, sub in (
        (winreg.HKEY_CURRENT_USER, r"Software\Tencent\xwechat"),
        (winreg.HKEY_CURRENT_USER, r"Software\Tencent\xwechat\config"),
        (winreg.HKEY_CURRENT_USER, r"Software\Tencent\WeChat"),
    ):
        try:
            key = winreg.OpenKey(hive, sub)
        except OSError:
            continue
        try:
            i = 0
            while True:
                try:
                    name, data, _ = winreg.EnumValue(key, i)
                except OSError:
                    break
                i += 1
                if not isinstance(data, str) or not data.strip():
                    continue
                low = name.lower()
                if "path" in low or "dir" in low or "save" in low:
                    dirs.append(data.strip())
        finally:
            winreg.CloseKey(key)
    return dirs


def _abs_root(path: str) -> str:
    p = os.path.normpath(path or "")
    if re.match(r"^[A-Za-z]:$", p):          
        p = p + os.sep
    return p


def _locate_account_root(root: Optional[str]) -> Optional[str]:
    if not root or not os.path.isdir(root):
        return None
    root = _abs_root(root)
    candidates = [root]
    for name in ("xwechat_files", "WeChat Files", "xwechat_files_data"):
        candidates.append(os.path.join(root, name))
    seen = set()
    for cand in candidates:
        cand = _abs_root(cand)
        if cand in seen or not os.path.isdir(cand):
            continue
        seen.add(cand)
        try:
            dirs = os.listdir(cand)
        except OSError:
            continue
        if any(
            os.path.isdir(os.path.join(cand, d, "db_storage"))
            for d in dirs
        ):
            return cand
    return None


def auto_detect_db_dir() -> Optional[str]:
    for cfg_dir in _config_candidates():
        if not os.path.isdir(cfg_dir):
            continue
        for fp in glob.glob(os.path.join(cfg_dir, "*")):
            if os.path.isdir(fp):
                continue
            try:
                raw = open(fp, "r", encoding="utf-8").read(8192)
            except (UnicodeDecodeError, OSError):
                try:
                    raw = open(fp, "r", encoding="gbk").read(8192)
                except (UnicodeDecodeError, OSError):
                    continue
            path = _extract_path_from_config(raw)
            if not path:
                continue
            hit = _locate_account_root(path)
            if hit:
                return hit
    for p in _registry_data_dirs():
        hit = _locate_account_root(p)
        if hit:
            return hit
    userprofile = os.environ.get("USERPROFILE", "")
    for base in (os.path.join(userprofile, "Documents"), userprofile):
        hit = _locate_account_root(base)
        if hit:
            return hit
    return None
