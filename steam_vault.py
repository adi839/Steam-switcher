"""steam_vault.py - save and switch Steam "remembered" logins on one Windows PC.

Standard library only (ctypes + winreg). Used by steam_switcher.py.

Per account we keep four pieces, copied verbatim from Steam's own files:
  1. loginusers.vdf  users/<steamid64> { ... }
  2. config.vdf      InstallConfigStore/Software/Valve/Steam/Accounts/<accountname>
  3. local.vdf       MachineUserConfigStore/Software/Valve/Steam/ConnectCache/<key>   (DPAPI-sealed)
  4. config.vdf      InstallConfigStore/Authentication/RememberedMachineID/<key>      (may be absent)

Rules this module keeps:
  * No password is ever asked for, stored, printed or logged.
  * The ConnectCache blob is copied as sealed bytes. It is never re-encrypted. The only
    decryption is an in-memory "does it open for this Windows user?" check. Its output
    is wiped and freed straight away.
  * Live files are merged into, never replaced wholesale, and written atomically.
"""
from __future__ import annotations

import codecs
import csv
import ctypes
import ctypes.wintypes as wt
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import winreg
import zlib
from dataclasses import dataclass, field


class VaultError(Exception):
    """An error whose message is meant to be shown to the user as-is."""


class VdfError(VaultError):
    pass


# --------------------------------------------------------------------------------------
# VDF (Valve KeyValues text) editor that keeps the original bytes intact
# --------------------------------------------------------------------------------------

_ESCAPES = {"n": "\n", "t": "\t", "\\": "\\", '"': '"'}


@dataclass
class _Tok:
    kind: str  # "str", "{" or "}"
    value: str
    start: int
    end: int


def _tokenize(text: str):
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n\ufeff":
            i += 1
        elif c == "/" and text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c in "{}":
            yield _Tok(c, c, i, i + 1)
            i += 1
        elif c == '"':
            j, buf = i + 1, []
            while True:
                if j >= n:
                    raise VdfError(f"Unterminated string at offset {i}.")
                ch = text[j]
                if ch == "\\" and j + 1 < n:
                    buf.append(_ESCAPES.get(text[j + 1], "\\" + text[j + 1]))
                    j += 2
                    continue
                if ch == '"':
                    break
                buf.append(ch)
                j += 1
            yield _Tok("str", "".join(buf), i, j + 1)
            i = j + 1
        else:
            j = i
            while j < n and text[j] not in ' \t\r\n{}"':
                j += 1
            word = text[i:j]
            if not (word.startswith("[") and word.endswith("]")):  # skip [$WIN32] conditionals
                yield _Tok("str", word, i, j)
            i = j


@dataclass(eq=False)
class _Node:
    key: str | None
    depth: int
    start: int = 0
    end: int = 0
    value: str | None = None
    vspan: tuple[int, int] | None = None
    close: int | None = None
    children: list | None = None

    @property
    def is_block(self) -> bool:
        return self.children is not None

    def child(self, key: str):
        if self.children:
            k = key.lower()
            for c in self.children:
                if c.key.lower() == k:
                    return c
        return None


def _quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


class VdfDoc:
    """A VDF document that is edited in place: untouched text keeps its exact bytes."""

    def __init__(self, text: str = ""):
        if text.startswith("\ufeff"):
            text = text[1:]
        self.text = text
        self.eol = "\r\n" if "\r\n" in text else "\n"
        self._parse()

    def _parse(self):
        root = _Node(None, -1, children=[])
        stack, toks = [root], list(_tokenize(self.text))
        i = 0
        while i < len(toks):
            t = toks[i]
            if t.kind == "}":
                if len(stack) == 1:
                    raise VdfError(f"Unexpected '}}' at offset {t.start}.")
                node = stack.pop()
                node.close, node.end = t.start, t.end
                i += 1
                continue
            if t.kind == "{" or i + 1 >= len(toks):
                raise VdfError(f"Malformed VDF near offset {t.start}.")
            nxt, parent = toks[i + 1], stack[-1]
            if nxt.kind == "{":
                node = _Node(t.value, len(stack) - 1, start=t.start, children=[])
                parent.children.append(node)
                stack.append(node)
            elif nxt.kind == "str":
                parent.children.append(_Node(t.value, len(stack) - 1, start=t.start, end=nxt.end,
                                             value=nxt.value, vspan=(nxt.start, nxt.end)))
            else:
                raise VdfError(f"Malformed VDF near offset {nxt.start}.")
            i += 2
        if len(stack) != 1:
            raise VdfError("Unclosed '{' in VDF file.")
        self.root = root

    # ---- reading ----
    def find(self, path):
        node = self.root
        for k in path:
            node = node.child(k) if node.is_block else None
            if node is None:
                return None
        return node

    def raw(self, node: _Node) -> str:
        """The node's exact text, with its own nesting indentation removed and '\\n' line ends."""
        lines = self.text[node.start:node.end].replace("\r\n", "\n").split("\n")
        out = [lines[0]]
        for ln in lines[1:]:
            k = 0
            while k < node.depth and k < len(ln) and ln[k] == "\t":
                k += 1
            out.append(ln[k:])
        return "\n".join(out)

    # ---- editing (each edit re-parses, so node objects never go stale) ----
    def _insert(self, parent: _Node, raw: str):
        ind = "\t" * (parent.depth + 1)
        lines = raw.replace("\r\n", "\n").split("\n")
        body = self.eol.join(ind + ln for ln in lines) + self.eol
        t = self.text
        if parent.close is None:  # top level: append
            if t and not t.endswith("\n"):
                t += self.eol
            t += body
        else:
            ls = t.rfind("\n", 0, parent.close) + 1
            if t[ls:parent.close].strip() == "":
                t = t[:ls] + body + t[ls:]
            else:  # closing brace shares its line with other content
                t = t[:parent.close] + self.eol + body + "\t" * max(parent.depth, 0) + t[parent.close:]
        self.text = t
        self._parse()

    def ensure_block(self, path) -> _Node:
        for i in range(1, len(path) + 1):
            node = self.find(path[:i])
            if node is None:
                self._insert(self.find(path[:i - 1]), f"{_quote(path[i - 1])}\n{{\n}}")
            elif not node.is_block:
                raise VdfError(f"'{'/'.join(path[:i])}' is a value, expected a section.")
        return self.find(path)

    def insert_raw(self, path, raw: str):
        self._insert(self.ensure_block(path), raw)

    def set_value(self, path, key: str, value: str):
        parent = self.ensure_block(path)
        node = parent.child(key)
        if node is None:
            self._insert(parent, f"{_quote(key)}\t\t{_quote(value)}")
        elif node.is_block:
            raise VdfError(f"'{'/'.join(list(path) + [key])}' is a section, expected a value.")
        elif node.value != value:
            a, b = node.vspan
            self.text = self.text[:a] + _quote(value) + self.text[b:]
            self._parse()


# --------------------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------------------

def read_text(path: str) -> str | None:
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return None
    if raw.startswith(codecs.BOM_UTF8):
        raw = raw[len(codecs.BOM_UTF8):]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise VaultError(f"{path} is not valid UTF-8, so it was left untouched.")


def atomic_write_text(path: str, text: str):
    """UTF-8 without BOM, line endings exactly as given, temp file + os.replace."""
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_bytes(path: str, data: bytes):
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(10):  # antivirus / indexers can hold the target for a moment
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.2)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


@dataclass
class SteamPaths:
    steam_dir: str
    local_vdf: str

    @property
    def loginusers(self):
        return os.path.join(self.steam_dir, "config", "loginusers.vdf")

    @property
    def config(self):
        return os.path.join(self.steam_dir, "config", "config.vdf")

    @property
    def exe(self):
        return os.path.join(self.steam_dir, "steam.exe")

    def files(self):
        return {"loginusers": self.loginusers, "config": self.config, "local": self.local_vdf}

    @classmethod
    def detect(cls) -> "SteamPaths":
        steam_dir = None
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                steam_dir = os.path.normpath(winreg.QueryValueEx(k, "SteamPath")[0])
        except OSError:
            pass
        if not steam_dir or not os.path.isdir(steam_dir):
            steam_dir = r"C:\Program Files (x86)\Steam"
        local = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Steam", "local.vdf")
        return cls(steam_dir, local)


# --------------------------------------------------------------------------------------
# DPAPI check and Windows identity
# --------------------------------------------------------------------------------------

class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
_crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(_BLOB), ctypes.c_void_p, ctypes.POINTER(_BLOB),
                                        ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(_BLOB)]
_crypt32.CryptUnprotectData.restype = wt.BOOL
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
_kernel32.LocalFree.restype = ctypes.c_void_p
_kernel32.GetCurrentProcess.restype = wt.HANDLE
_kernel32.CloseHandle.argtypes = [wt.HANDLE]
_advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
_advapi32.GetTokenInformation.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD,
                                          ctypes.POINTER(wt.DWORD)]
_advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.LPWSTR)]

_CRYPTPROTECT_UI_FORBIDDEN = 0x1


def _blob(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def token_opens(account_name: str, hexblob: str) -> bool:
    """True if this Windows user can open the sealed ConnectCache blob for account_name.

    The plaintext is zeroed and freed immediately and never leaves this function."""
    try:
        sealed = bytes.fromhex(hexblob)
    except (ValueError, TypeError):
        return False
    if not sealed:
        return False
    inb, _k1 = _blob(sealed)
    ent, _k2 = _blob(account_name.encode("utf-8"))
    out = _BLOB()
    ok = _crypt32.CryptUnprotectData(ctypes.byref(inb), None, ctypes.byref(ent), None, None,
                                     _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out))
    if ok:
        ctypes.memset(out.pbData, 0, out.cbData)
        _kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))
    return bool(ok)


def connectcache_key(account_name: str) -> str:
    # crc32(account name) as 8 hex digits + "1": checked against a real install. It is only
    # used as a first guess. Ownership is always confirmed with token_opens().
    return format(zlib.crc32(account_name.encode("utf-8")) & 0xFFFFFFFF, "08x") + "1"


def _current_user_sid() -> str:
    token = wt.HANDLE()
    if not _advapi32.OpenProcessToken(_kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = wt.DWORD()
        _advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # 1 = TokenUser
        buf = ctypes.create_string_buffer(size.value)
        if not _advapi32.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        psid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        text = wt.LPWSTR()
        if not _advapi32.ConvertSidToStringSidW(psid, ctypes.byref(text)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return text.value
        finally:
            _kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
    finally:
        _kernel32.CloseHandle(token)


def _machine_guid() -> str:
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                        winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
        return winreg.QueryValueEx(k, "MachineGuid")[0]


_fp_cache = None


def fingerprint() -> dict:
    """Which Windows user on which PC DPAPI tokens are bound to."""
    global _fp_cache
    if _fp_cache is None:
        _fp_cache = {"user_sid": _current_user_sid(), "machine_guid": _machine_guid()}
    return dict(_fp_cache)


# --------------------------------------------------------------------------------------
# Capturing pieces from the live files
# --------------------------------------------------------------------------------------

USERS = ("users",)
ACCOUNTS_PATHS = (("InstallConfigStore", "Software", "Valve", "Steam", "Accounts"),  # seen on real installs
                  ("InstallConfigStore", "Accounts"))
CONNECTCACHE = ("MachineUserConfigStore", "Software", "Valve", "Steam", "ConnectCache")
MACHINE_ID = ("InstallConfigStore", "Authentication", "RememberedMachineID")

REQUIRED_PIECES = ("loginusers", "accounts", "connectcache")
PIECE_LABELS = {
    "loginusers": "loginusers.vdf entry",
    "accounts": "config.vdf Accounts entry",
    "connectcache": "saved login token (ConnectCache)",
    "machineid": "RememberedMachineID",
}


@dataclass
class Capture:
    steamid: str
    account_name: str
    persona: str
    pieces: dict = field(default_factory=dict)

    @property
    def missing(self):
        return [p for p in REQUIRED_PIECES if p not in self.pieces]


def _live_docs(paths: SteamPaths) -> dict:
    docs = {}
    for name, path in paths.files().items():
        try:
            docs[name] = VdfDoc(read_text(path) or "")
        except VdfError as e:
            raise VaultError(f"Could not read {path}: {e}")
    return docs


def _value(block, key, default=""):
    n = block.child(key) if block is not None and block.is_block else None
    return n.value if n is not None and n.value is not None else default


def _collect(docs: dict, steamid: str, name: str) -> Capture:
    lu, cfg, loc = docs["loginusers"], docs["config"], docs["local"]
    blk = lu.find(USERS + (steamid,))
    cap = Capture(steamid, name, _value(blk, "PersonaName", name))
    if blk is not None and blk.is_block:
        cap.pieces["loginusers"] = lu.raw(blk)

    for p in ACCOUNTS_PATHS:
        node = cfg.find(p + (name,))
        if node is not None:
            cap.pieces["accounts"] = cfg.raw(node)
            break

    found, guess = None, connectcache_key(name)
    cc = loc.find(CONNECTCACHE)
    if cc is not None and cc.is_block:
        first = cc.child(guess)
        for node in ([first] if first else []) + [c for c in cc.children if c is not first]:
            if not node.is_block and token_opens(name, node.value):
                found = node
                break
    if found is not None:
        cap.pieces["connectcache"] = {"key": found.key, "value": found.value}

    mid = cfg.find(MACHINE_ID + ((found.key if found else guess),))
    if mid is not None and not mid.is_block and mid.value:
        cap.pieces["machineid"] = {"key": mid.key, "value": mid.value}
    return cap


def list_remembered(paths: SteamPaths) -> list[Capture]:
    """Every account Steam currently lists in loginusers.vdf, with whatever pieces exist."""
    docs = _live_docs(paths)
    users = docs["loginusers"].find(USERS)
    out = []
    for blk in (users.children if users is not None and users.is_block else []):
        name = _value(blk, "AccountName") if blk.is_block else ""
        if name:
            out.append(_collect(docs, blk.key, name))
    return out


def current_account_name(registry=None) -> str | None:
    return (registry or SteamRegistry()).get_autologin() or None


def apply_capture(acc: dict, cap: Capture) -> bool:
    """Copy present pieces into an account record. Existing pieces are never removed."""
    pieces = acc.setdefault("pieces", {})
    changed = False
    for k, v in cap.pieces.items():
        if pieces.get(k) != v:
            pieces[k] = v
            changed = True
    if "connectcache" in cap.pieces and acc.get("bound_to") != fingerprint():
        acc["bound_to"] = fingerprint()
        changed = True
    acc["user"], acc["sid"] = cap.account_name, cap.steamid
    if changed:
        acc["captured_at"] = time.time()
    return changed


def missing_pieces(acc: dict) -> list[str]:
    pieces = acc.get("pieces") or {}
    return [PIECE_LABELS[p] for p in REQUIRED_PIECES if p not in pieces]


_open_cache: dict = {}


def binding_problem(acc: dict) -> str | None:
    """Explains why this account's saved token cannot work here, or None if it can."""
    bound = acc.get("bound_to")
    if bound:
        fp = fingerprint()
        if bound.get("machine_guid") != fp["machine_guid"]:
            return ("This account was saved on a different PC. Its login token is locked to that PC "
                    "and cannot work here. Log into it once in Steam on this PC, then save it again.")
        if bound.get("user_sid") != fp["user_sid"]:
            return ("This account was saved under a different Windows user. Its login token is locked "
                    "to that user. Log into it once in Steam as this user, then save it again.")
    cc = (acc.get("pieces") or {}).get("connectcache")
    if cc:
        key = (acc.get("user", ""), cc["value"])
        if key not in _open_cache:
            _open_cache[key] = token_opens(acc.get("user", ""), cc["value"])
        if not _open_cache[key]:
            return ("The saved login token cannot be opened by this Windows user on this PC "
                    "(it was copied from elsewhere or is damaged). Log into the account once in "
                    "Steam, then save it again.")
    return None


# --------------------------------------------------------------------------------------
# Steam process + registry
# --------------------------------------------------------------------------------------

STEAM_PROCESSES = ("steam.exe", "steamwebhelper.exe", "steamservice.exe")
_NO_WINDOW = 0x08000000
_DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


class SteamProcesses:
    def running(self) -> list[str]:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                             errors="replace", creationflags=_NO_WINDOW).stdout
        names = {row[0].lower() for row in csv.reader(io.StringIO(out)) if row}
        return [p for p in STEAM_PROCESSES if p in names]

    def _wait_gone(self, seconds: float) -> bool:
        end = time.time() + seconds
        while time.time() < end:
            if not self.running():
                return True
            time.sleep(0.5)
        return not self.running()

    def stop(self, steam_exe: str):
        """Make sure no Steam process is alive, or raise VaultError."""
        alive = self.running()
        if not alive:
            return
        if "steam.exe" in alive and os.path.exists(steam_exe):
            # Polite shutdown first, so Steam writes its own files before we read them.
            subprocess.Popen([steam_exe, "-shutdown"], creationflags=_NO_WINDOW)
            if self._wait_gone(12):
                return
        for p in self.running():
            subprocess.run(["taskkill", "/F", "/T", "/IM", p], capture_output=True, creationflags=_NO_WINDOW)
        if not self._wait_gone(15):
            raise VaultError(f"Could not close {', '.join(self.running())}. Close Steam yourself "
                             "(steamservice.exe may need admin rights) and try again.")

    def start(self, steam_exe: str):
        if not os.path.exists(steam_exe):
            raise VaultError(f"Steam was not found at {steam_exe}.")
        subprocess.Popen([steam_exe], cwd=os.path.dirname(steam_exe), creationflags=_DETACHED, close_fds=True)


class SteamRegistry:
    KEY = r"Software\Valve\Steam"

    def get_autologin(self) -> str | None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY) as k:
                return winreg.QueryValueEx(k, "AutoLoginUser")[0]
        except FileNotFoundError:
            return None

    def set_autologin(self, value: str | None):
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, self.KEY, 0, winreg.KEY_SET_VALUE) as k:
            if value is None:
                try:
                    winreg.DeleteValue(k, "AutoLoginUser")
                except FileNotFoundError:
                    pass
            else:
                winreg.SetValueEx(k, "AutoLoginUser", 0, winreg.REG_SZ, value)


# --------------------------------------------------------------------------------------
# Switching
# --------------------------------------------------------------------------------------

@dataclass
class SwitchReport:
    account_name: str
    missing: list
    backup_dir: str
    written: list


class Switcher:
    def __init__(self, paths: SteamPaths, backup_root: str, registry=None, processes=None, keep_backups=10):
        self.paths = paths
        self.backup_root = backup_root
        self.registry = registry or SteamRegistry()
        self.processes = processes or SteamProcesses()
        self.keep_backups = keep_backups
        self._lock = threading.Lock()

    # -- reading --
    def refresh_from_live(self, accounts: list[dict]) -> bool:
        """Pick up fresher pieces Steam itself wrote (tokens get renewed). Read-only on Steam's side."""
        by_name = {c.account_name.lower(): c for c in list_remembered(self.paths)}
        changed = False
        for acc in accounts:
            cap = by_name.get((acc.get("user") or "").lower())
            if cap is not None:
                changed |= apply_capture(acc, cap)
        return changed

    # -- backup / restore --
    def _backup(self) -> str:
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        folder = os.path.join(self.backup_root, stamp)
        os.makedirs(folder, exist_ok=True)
        manifest = {"files": {}, "AutoLoginUser": self.registry.get_autologin()}
        for name, path in self.paths.files().items():
            if os.path.exists(path):
                shutil.copy2(path, os.path.join(folder, name + ".vdf"))
                manifest["files"][name] = path
            else:
                manifest["files"][name] = None
        with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)
        self._prune_backups()
        return folder

    def _prune_backups(self):
        try:
            dirs = sorted(d for d in os.listdir(self.backup_root)
                          if os.path.isdir(os.path.join(self.backup_root, d)))
        except FileNotFoundError:
            return
        for d in dirs[:-self.keep_backups]:
            shutil.rmtree(os.path.join(self.backup_root, d), ignore_errors=True)

    def restore(self, folder: str):
        with open(os.path.join(folder, "manifest.json"), encoding="utf-8") as f:
            manifest = json.load(f)
        for name, path in self.paths.files().items():
            saved = os.path.join(folder, name + ".vdf")
            if manifest["files"].get(name):
                with open(saved, "rb") as f:
                    atomic_write_bytes(path, f.read())  # byte-for-byte original
            elif os.path.exists(path):
                os.remove(path)
        self.registry.set_autologin(manifest["AutoLoginUser"])

    # -- merge --
    @staticmethod
    def merge(acc: dict, texts: dict) -> dict:
        """Return new text for each live file with this account's pieces merged in."""
        name, sid = acc["user"], acc["sid"]
        pieces = acc.get("pieces") or {}
        now = str(int(time.time()))

        lu = VdfDoc(texts.get("loginusers") or "")
        lu.ensure_block(USERS)
        if lu.find(USERS + (sid,)) is None and pieces.get("loginusers"):
            lu.insert_raw(USERS, pieces["loginusers"])
        for key in [c.key for c in lu.find(USERS).children if c.is_block]:
            p = USERS + (key,)
            if key == sid:
                lu.set_value(p, "RememberPassword", "1")
                lu.set_value(p, "AutoLogin", "1")
                lu.set_value(p, "timestamp", now)
            else:
                lu.set_value(p, "AutoLogin", "0")
            if lu.find(p + ("MostRecent",)) is not None:  # only if this Steam build writes it
                lu.set_value(p, "MostRecent", "1" if key == sid else "0")

        cfg = VdfDoc(texts.get("config") or "")
        acc_path = next((p for p in ACCOUNTS_PATHS if cfg.find(p) is not None), ACCOUNTS_PATHS[0])
        if cfg.find(acc_path + (name,)) is None and pieces.get("accounts"):
            cfg.insert_raw(acc_path, pieces["accounts"])
        mid = pieces.get("machineid")
        if mid and cfg.find(MACHINE_ID + (mid["key"],)) is None:
            cfg.set_value(MACHINE_ID, mid["key"], mid["value"])

        loc = VdfDoc(texts.get("local") or "")
        cc = pieces.get("connectcache")
        if cc:
            live = loc.find(CONNECTCACHE + (cc["key"],))
            if live is None or (live.value != cc["value"] and not token_opens(name, live.value or "")):
                loc.set_value(CONNECTCACHE, cc["key"], cc["value"])

        return {"loginusers": lu.text, "config": cfg.text, "local": loc.text}

    # -- the switch --
    def switch(self, acc: dict, accounts: list[dict], status=lambda s: None) -> SwitchReport:
        if not self._lock.acquire(blocking=False):
            raise VaultError("A switch is already running.")
        try:
            if not acc.get("user") or not acc.get("sid"):
                raise VaultError("This account has no Steam account name / SteamID saved yet.")
            problem = binding_problem(acc)
            if problem:
                raise VaultError(problem)

            status("Closing Steam...")                                         # 1
            self.processes.stop(self.paths.exe)
            if self.processes.running():
                raise VaultError("Steam is still running, nothing was changed.")

            status("Reading Steam files...")
            self.refresh_from_live(accounts)
            problem = binding_problem(acc)
            if problem:
                raise VaultError(problem)

            backup = self._backup()                                            # 2
            files = self.paths.files()
            before = {k: read_text(p) for k, p in files.items()}
            after = self.merge(acc, before)                                    # 3 (in memory)

            written = []
            try:
                self.registry.set_autologin(acc["user"])                       # 4
                for k, path in files.items():                                  # 5
                    if after[k] != (before[k] or "") or (before[k] is None and after[k]):
                        atomic_write_text(path, after[k])
                        written.append(k)
            except Exception as e:
                try:
                    self.restore(backup)
                except Exception as e2:
                    raise VaultError(f"Writing failed ({e}) and restoring the backup also failed ({e2}). "
                                     f"Your original files are in {backup}.")
                raise VaultError(f"Writing Steam's files failed ({e}). Everything was restored.")

            status("Starting Steam...")                                        # 6
            self.processes.start(self.paths.exe)
            return SwitchReport(acc["user"], missing_pieces(acc), backup, written)
        finally:
            self._lock.release()
