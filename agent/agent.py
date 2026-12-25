#!/usr/bin/env python3
"""
GalVault Local Agent v1.2.0 (Windows)
Pure Python 3.10+ standard-library + Windows ctypes HTTP/Relay helper agent for local visual novel libraries.
Zero third-party packages required.
"""

from __future__ import annotations

import ctypes
import datetime
import hashlib
import json
import logging
import os
import queue
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

if os.name == "nt":
    from ctypes import wintypes
else:
    wintypes = None  # type: ignore[assignment]

VERSION = "1.2.0"

AGENT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(AGENT_DIR, "config.json")
EXAMPLE_CONFIG_PATH = os.path.join(AGENT_DIR, "config.example.json")
LOG_PATH = os.path.join(AGENT_DIR, "agent.log")

DEFAULT_CONFIG: dict[str, Any] = {
    "host": "127.0.0.1",
    "port": 18765,
    "local_root": r"C:\Games\VisualNovels",
    "nas_smb_root": r"\\nas.local\games",
    "server_url": "http://nas.local:8899",
    "bz_path": r"C:\Program Files\Bandizip\bz.exe",
    "sevenzip_path": r"C:\Program Files\7-Zip\7z.exe",
    "le_proc_path": "",
    "collection_folders": [],
    "agent_token": "",
    "enable_tray": True,
}

IGNORED_TOP_DIRS = {".accelerate", "_tools"}

TARGET_FOLDER_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
ARCHIVE_ZIP_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+\.zip$")
VALID_ARCHIVE_CATEGORIES = ("03_Single_Games", "02_Series", "01_Mega_Collections")

PRECOMPRESSED_EXTS = {
    ".xp3", ".rpa", ".pfs", ".pac", ".arc", ".ypf",
    ".7z", ".rar", ".zip",
    ".ogg", ".mp3", ".mp4", ".mpg", ".avi", ".wmv", ".webm", ".mkv",
    ".png", ".jpg", ".jpeg", ".webp",
}

SAVE_EXCLUDED_EXTS = {
    ".xp3", ".rpa", ".pfs", ".pac", ".arc", ".ypf", ".dll", ".exe",
}
SAVE_ROOT_FILE_EXTS = {".sav", ".ksd", ".sd", ".bgi"}
SAVE_MAX_FILE_BYTES = 64 * 1024 * 1024  # 64 MB
SAVE_MAX_SNAPSHOTS = 15

GENERIC_SAVE_STEMS = {
    "game", "main", "start", "setup", "siglusengine", "bgi", "cs2",
    "ntleac", "leproc", "advhd", "cmvs32", "cmvs64", "install", "config",
    "launcher", "startgame", "unitycrashhandler64", "unitycrashhandler32",
    "rio", "ai6win", "boot", "startup", "unins000",
}

SINGLE_GAME_RESOURCE_DIRS = {
    "data", "savedata", "save", "saves", "plugin", "plugins", "dll",
    "bgm", "voice", "movie", "movies", "pac", "renpy", "lib", "game",
    "www", "bepinex", "monobleedingedge", "userdata", "sound", "se",
    "wav", "koe", "mov", "g00", "gan", "system", "manual", "docs",
    "__macosx",
}

NON_GAME_EXE_RE = re.compile(
    r"("
    r"unins|unitycrashhandler|dxsetup|vcredist|"
    r"ファイル破損|bhvc\.exe|config|setting|エンジン設定|僄儞僕儞愝掕|"
    r"delfile|sigchk|acmp\.exe|check|(?<!汉化)补丁|patch|"
    r"iupdate\.exe|cfg_chs\.exe|pythonw?\.exe|zsync(?:make)?\.exe|字体修改器|开始游戏\.exe"
    r")",
    re.IGNORECASE,
)

NON_GAME_SUBDIR_RE = re.compile(
    r"("
    r"补丁|patch|原启动文件|backup|备份|全cg|存档|^lib$|^reipatcher$|"
    r"^crack$|^chs_patch|^append_and_fix"
    r")",
    re.IGNORECASE,
)

IGNORED_COLLECTION_SUBDIR_RE = re.compile(
    r"^(?:_tmp_|\.|补丁|全cg|存档|save|特典|backup|备份|manual|config|cursor|plugin|bgm|dat|wav|koe|mov|g00|gan|ptclpi|dic|htvoice|movie|html|standalone|bepinex|monobleedingedge|reipatcher|setup|data$)",
    re.IGNORECASE,
)

CHINESE_LAUNCHER_RE = re.compile(
    r"(_chs|_cn|_gb|_cht|汉化|开始游戏|中文|不用转区|_ch(?=[_.\-]|$))",
    re.IGNORECASE,
)

AI_LAUNCHER_RE = re.compile(r"_ai(?=[_.\-]|$)", re.IGNORECASE)
CRACK_LAUNCHER_RE = re.compile(r"_crack(?=[_.\-\d]|$)", re.IGNORECASE)

GENERIC_ENGINE_EXE_RE = re.compile(
    r"^(cs2|siglusengine|bgi|advhd|cmvs32|cmvs64|rio|ai6win)\.exe$",
    re.IGNORECASE,
)

WRAPPER_OR_INSTALLER_EXE_RE = re.compile(
    r"(^(setup|install|bootmenu|bootstrap|startup|launch|start)\.exe$|-32\.exe$)",
    re.IGNORECASE,
)

INNER_ARCHIVE_EXTS = (".7z", ".rar", ".zip", ".7z.001", ".part1.rar", ".part01.rar", ".tgz", ".tar.gz")
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)

CONFIG_LOCK = threading.RLock()
CONFIG: dict[str, Any] = dict(DEFAULT_CONFIG)

ACTIVE_SESSIONS_LOCK = threading.RLock()
ACTIVE_SESSIONS: dict[str, dict[str, Any]] = {}


def setup_logging() -> logging.Logger:
    logger = logging.getLogger("galvault_agent")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("[%(asctime)s] %(levelname)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    try:
        fh = logging.FileHandler(LOG_PATH, encoding="utf-8", delay=True)
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except OSError:
        pass
    if sys.stderr is not None:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(fmt)
        logger.addHandler(sh)
    return logger


LOG = setup_logging()


def _write_config_atomic(cfg: dict[str, Any]) -> None:
    tmp_path = CONFIG_PATH + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp_path, CONFIG_PATH)
    except OSError as exc:
        LOG.warning("Failed to persist config.json: %s", exc)
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass


def load_config(create_if_missing: bool = False) -> dict[str, Any]:
    """Load config.json, optionally auto-creating it from config.example.json or defaults if missing."""
    with CONFIG_LOCK:
        cfg = dict(DEFAULT_CONFIG)
        if os.path.isfile(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    cfg.update(loaded)
            except Exception as exc:
                LOG.warning("Failed to read config.json (%s), using defaults.", exc)
        else:
            if os.path.isfile(EXAMPLE_CONFIG_PATH):
                try:
                    with open(EXAMPLE_CONFIG_PATH, "r", encoding="utf-8") as f:
                        loaded = json.load(f)
                    if isinstance(loaded, dict):
                        cfg.update(loaded)
                except Exception as exc:
                    LOG.warning("Failed to read config.example.json (%s), using defaults.", exc)
            if create_if_missing:
                _write_config_atomic(cfg)
                LOG.info(
                    "Created initial %s from defaults. Please edit local_root, nas_smb_root, and server_url.",
                    CONFIG_PATH,
                )
        if isinstance(cfg.get("server_url"), str):
            cfg["server_url"] = cfg["server_url"].strip().rstrip("/")
        if not isinstance(cfg.get("collection_folders"), list):
            cfg["collection_folders"] = []
        CONFIG.clear()
        CONFIG.update(cfg)
        return dict(CONFIG)


def save_config(updates: dict[str, Any]) -> dict[str, Any]:
    with CONFIG_LOCK:
        CONFIG.update(updates)
        if isinstance(CONFIG.get("server_url"), str):
            CONFIG["server_url"] = CONFIG["server_url"].strip().rstrip("/")
        tmp_path = CONFIG_PATH + ".tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(CONFIG, f, ensure_ascii=False, indent=2)
                f.write("\n")
            os.replace(tmp_path, CONFIG_PATH)
        except OSError as exc:
            LOG.warning("Failed to persist config.json: %s", exc)
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
        return dict(CONFIG)


def get_config() -> dict[str, Any]:
    with CONFIG_LOCK:
        return dict(CONFIG)


load_config()


# ---------------------------------------------------------------------------
# Server HTTP Client Helper (with optional X-Agent-Token)
# ---------------------------------------------------------------------------

def _server_headers(cfg: dict[str, Any] | None = None) -> dict[str, str]:
    c = cfg if cfg is not None else get_config()
    headers = {"Content-Type": "application/json; charset=utf-8"}
    token = (c.get("agent_token") or "").strip()
    if token:
        headers["X-Agent-Token"] = token
    return headers


def _post_to_server(
    endpoint_path: str,
    payload: dict[str, Any],
    server_url: str | None = None,
    timeout: float = 15.0,
) -> tuple[bool, int, Any, str]:
    cfg = get_config()
    target_url = (server_url or cfg.get("server_url") or "").strip().rstrip("/")
    if not target_url:
        return False, 0, None, "未配置 server_url"

    endpoint = f"{target_url}{endpoint_path}"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers=_server_headers(cfg),
        method="POST",
    )
    direct_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with direct_opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed: Any = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                parsed = {"raw": raw}
            return True, int(resp.status), parsed, ""
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        msg = f"服务端返回错误 HTTP {exc.code}: {err_body or exc.reason}"
        return False, int(exc.code), None, msg
    except Exception as exc:
        msg = f"无法连接到 GalVault 服务端 ({endpoint}): {exc}"
        return False, 0, None, msg


# ---------------------------------------------------------------------------
# Path Safety & Filesystem Utilities
# ---------------------------------------------------------------------------

def _validate_rel_parts(rel_path: str) -> list[str]:
    if not isinstance(rel_path, str):
        raise ValueError("路径必须是字符串")
    if "\x00" in rel_path:
        raise ValueError("路径包含非法字符")
    cleaned = rel_path.strip().replace("\\", "/")
    if not cleaned:
        return []
    if cleaned.startswith("/") or re.match(r"^[A-Za-z]:", cleaned):
        raise ValueError("不允许使用绝对路径")
    parts: list[str] = []
    for part in cleaned.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError("不允许包含上级目录跳转 (..)")
        parts.append(part)
    return parts


def safe_resolve_local(base_dir: str, rel_path: str, allow_equal: bool = False) -> str:
    parts = _validate_rel_parts(rel_path)
    base_real = os.path.realpath(base_dir)
    target_candidate = os.path.join(base_real, *parts) if parts else base_real
    target_real = os.path.realpath(target_candidate)
    base_cmp = os.path.normcase(base_real)
    target_cmp = os.path.normcase(target_real)
    try:
        common = os.path.commonpath([base_cmp, target_cmp])
    except ValueError as exc:
        raise ValueError("目标路径越界") from exc
    if common != base_cmp:
        raise ValueError("目标路径不在允许的本地游戏目录内")
    if not allow_equal and target_cmp == base_cmp:
        raise ValueError("目标路径不能为根目录本身")
    return target_real


def safe_resolve_nas(nas_root: str, nas_rel_path: str) -> str:
    parts = _validate_rel_parts(nas_rel_path)
    if not parts:
        raise ValueError("NAS 归档路径不能为空")
    norm_root = os.path.normpath(nas_root)
    norm_target = os.path.normpath(os.path.join(norm_root, *parts))
    root_cmp = os.path.normcase(norm_root)
    target_cmp = os.path.normcase(norm_target)
    try:
        common = os.path.commonpath([root_cmp, target_cmp])
    except ValueError as exc:
        raise ValueError("NAS 路径越界") from exc
    if common != root_cmp or target_cmp == root_cmp:
        raise ValueError("目标文件不在允许的 NAS 根目录内")
    return norm_target


def _handle_rmtree_error(func: Any, path: str, _exc_info: Any) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError:
        pass


def rmtree_force(path: str) -> None:
    if os.path.exists(path):
        shutil.rmtree(path, onerror=_handle_rmtree_error)


def calc_dir_size_bytes(folder_path: str) -> int:
    total = 0
    stack = [folder_path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def bytes_to_gb(size_bytes: int, digits: int = 2) -> float:
    return round(size_bytes / (1024 ** 3), digits)


def _now_iso() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _run_silent(cmd: list[str], cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
    )


def _run_silent_bytes(cmd: list[str], cwd: str | None = None) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=CREATE_NO_WINDOW,
    )


def _decode_console_bytes(data: bytes) -> str:
    if not data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("mbcs", errors="replace")


# ---------------------------------------------------------------------------
# Win32 Process Enumeration via ctypes (Zero Subprocess Overhead)
# ---------------------------------------------------------------------------

if os.name == "nt":
    TH32CS_SNAPPROCESS = 0x00000002
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _kernel32.Process32FirstW.restype = wintypes.BOOL
    _kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _kernel32.Process32NextW.restype = wintypes.BOOL
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL


def _find_pids_under_dir(target_dir: str) -> list[int]:
    """Return PIDs of running processes whose executable image path resides under target_dir."""
    if os.name != "nt" or not target_dir:
        return []
    target_real_cmp = os.path.normcase(os.path.realpath(target_dir))
    my_pid = os.getpid()
    matched: list[int] = []

    snap = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return matched

    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if not _kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            return matched

        buf = ctypes.create_unicode_buffer(1024)
        while True:
            pid = int(entry.th32ProcessID)
            if pid > 4 and pid != my_pid:
                hproc = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                if hproc:
                    try:
                        size = wintypes.DWORD(len(buf))
                        if _kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
                            img_path = buf.value
                            if img_path:
                                try:
                                    img_cmp = os.path.normcase(os.path.realpath(img_path))
                                    if os.path.commonpath([target_real_cmp, img_cmp]) == target_real_cmp:
                                        matched.append(pid)
                                except ValueError:
                                    pass
                    finally:
                        _kernel32.CloseHandle(hproc)
            if not _kernel32.Process32NextW(snap, ctypes.byref(entry)):
                break
    except Exception as exc:
        LOG.debug("Process scan failed: %s", exc)
    finally:
        _kernel32.CloseHandle(snap)

    return matched


def _is_game_dir_running(target_dir: str, local_rel_path: str = "") -> bool:
    target_cmp = os.path.normcase(os.path.realpath(target_dir))
    norm_rel = local_rel_path.strip().replace("\\", "/").lower()
    with ACTIVE_SESSIONS_LOCK:
        for key, info in ACTIVE_SESSIONS.items():
            if norm_rel and key.lower() == norm_rel:
                return True
            sess_dir = info.get("target_dir") or ""
            if sess_dir:
                try:
                    sess_cmp = os.path.normcase(os.path.realpath(sess_dir))
                    if os.path.commonpath([target_cmp, sess_cmp]) == target_cmp:
                        return True
                except ValueError:
                    pass
    return bool(_find_pids_under_dir(target_dir))


# ---------------------------------------------------------------------------
# Smart .exe Discovery & Local Scanner
# ---------------------------------------------------------------------------

def _rank_exe(rel_path: str) -> tuple[int, int, str]:
    """Return sort key (priority_tier, depth_rank, lowercase_rel)."""
    parts = rel_path.split("/")
    filename = parts[-1]
    depth = len(parts) - 1

    if depth == 0:
        depth_rank = 0
    elif depth == 1 and parts[0].lower() == "game":
        depth_rank = 1
    else:
        depth_rank = depth + 1

    if CHINESE_LAUNCHER_RE.search(filename):
        tier = 0
    elif AI_LAUNCHER_RE.search(filename):
        tier = 1
    elif CRACK_LAUNCHER_RE.search(filename):
        tier = 2
    elif WRAPPER_OR_INSTALLER_EXE_RE.search(filename):
        tier = 5
    elif GENERIC_ENGINE_EXE_RE.search(filename):
        tier = 4
    else:
        tier = 3

    return (tier, depth_rank, rel_path.lower())


def _is_in_non_game_subdir(rel_path: str) -> bool:
    parts = rel_path.split("/")[:-1]
    for seg in parts:
        if NON_GAME_SUBDIR_RE.search(seg):
            return True
    return False


def find_game_exes(folder_path: str, max_depth: int = 2) -> list[str]:
    """Discover and rank game .exe files at depth 0..max_depth relative to folder_path."""
    all_exes: list[str] = []

    def _walk(current_dir: str, rel_prefix: str, depth: int) -> None:
        try:
            with os.scandir(current_dir) as it:
                entries = list(it)
        except OSError:
            return
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                name = entry.name
                rel = f"{rel_prefix}/{name}" if rel_prefix else name
                if entry.is_file(follow_symlinks=False):
                    if name.lower().endswith(".exe"):
                        all_exes.append(rel)
                elif entry.is_dir(follow_symlinks=False) and depth < max_depth:
                    _walk(entry.path, rel, depth + 1)
            except OSError:
                continue

    _walk(folder_path, "", 0)
    if not all_exes:
        return []

    primary: list[str] = []
    secondary: list[str] = []
    for rel in all_exes:
        filename = rel.rsplit("/", 1)[-1]
        if NON_GAME_EXE_RE.search(filename):
            continue
        if _is_in_non_game_subdir(rel):
            secondary.append(rel)
        else:
            primary.append(rel)

    if primary:
        chosen = primary
    elif secondary:
        chosen = secondary
    else:
        chosen = all_exes

    chosen.sort(key=_rank_exe)
    return chosen


def _has_direct_exe(folder_path: str) -> bool:
    try:
        with os.scandir(folder_path) as it:
            for entry in it:
                try:
                    if entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(".exe"):
                        return True
                except OSError:
                    continue
    except OSError:
        return False
    return False


def _list_subdirs(folder_path: str) -> list[os.DirEntry[str]]:
    subdirs: list[os.DirEntry[str]] = []
    try:
        with os.scandir(folder_path) as it:
            for entry in it:
                try:
                    if not entry.is_symlink() and entry.is_dir(follow_symlinks=False):
                        subdirs.append(entry)
                except OSError:
                    continue
    except OSError:
        return []
    subdirs.sort(key=lambda e: e.name.lower())
    return subdirs


def _is_nested_subcollection(folder_path: str) -> bool:
    """Detect collection or intermediate pack folders with >=2 sub-game directories and no root .exe."""
    if _has_direct_exe(folder_path):
        return False
    subdirs = [
        d for d in _list_subdirs(folder_path)
        if not IGNORED_COLLECTION_SUBDIR_RE.search(d.name)
    ]
    if len(subdirs) < 2:
        return False
    game_like = 0
    for d in subdirs:
        if find_game_exes(d.path, max_depth=1):
            game_like += 1
    return game_like >= 2 and game_like >= len(subdirs) // 2


def _is_collection_folder(folder_name: str, folder_path: str) -> bool:
    """
    Automatic structural collection detection:
    1. Folder name explicitly listed in config.json's "collection_folders"
    2. Folder name ends with _Collection or _Pack (case-insensitive)
    3. Folder contains >=2 sub-game directories and no root-level .exe
    """
    cfg = get_config()
    configured = {
        str(x).strip().lower()
        for x in (cfg.get("collection_folders") or [])
        if str(x).strip()
    }
    low = folder_name.lower()
    if low in configured:
        return True
    if low.endswith("_collection") or low.endswith("_pack"):
        return True
    return _is_nested_subcollection(folder_path)


def scan_local_games(local_root: str | None = None) -> dict[str, Any]:
    """Scan the local games directory and return the Server /api/local/sync payload."""
    root = local_root or get_config()["local_root"]
    items: list[dict[str, Any]] = []

    if not os.path.isdir(root):
        return {"local_root": root, "items": items}

    top_dirs = _list_subdirs(root)
    for entry in top_dirs:
        name = entry.name
        lower = name.lower()
        if lower in IGNORED_TOP_DIRS or lower.startswith("_tmp_") or lower.startswith("_stage_") or name.startswith("."):
            continue

        full_path = entry.path
        if _is_collection_folder(name, full_path):
            child_items: list[dict[str, Any]] = []
            collection_bytes = 0
            try:
                with os.scandir(full_path) as it:
                    direct_entries = sorted(it, key=lambda e: e.name.lower())
            except OSError:
                direct_entries = []

            for child in direct_entries:
                try:
                    if child.is_symlink():
                        continue
                    if child.is_file(follow_symlinks=False):
                        collection_bytes += child.stat(follow_symlinks=False).st_size
                        continue
                    if not child.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue

                sub_name = child.name
                sub_path = child.path
                if sub_name.startswith(".") or sub_name.lower().startswith("_tmp_"):
                    collection_bytes += calc_dir_size_bytes(sub_path)
                    continue

                if _is_nested_subcollection(sub_path):
                    nested_bytes = 0
                    try:
                        with os.scandir(sub_path) as sub_it:
                            nested_entries = sorted(sub_it, key=lambda e: e.name.lower())
                    except OSError:
                        nested_entries = []

                    for ep in nested_entries:
                        try:
                            if ep.is_symlink():
                                continue
                            if ep.is_file(follow_symlinks=False):
                                nested_bytes += ep.stat(follow_symlinks=False).st_size
                                continue
                            if not ep.is_dir(follow_symlinks=False):
                                continue
                        except OSError:
                            continue

                        ep_bytes = calc_dir_size_bytes(ep.path)
                        nested_bytes += ep_bytes
                        if ep.name.startswith(".") or ep.name.lower().startswith("_tmp_"):
                            continue
                        child_items.append(
                            {
                                "romaji_key": f"{sub_name}_{ep.name}",
                                "local_rel_path": f"{name}/{sub_name}/{ep.name}",
                                "parent_pack": name,
                                "local_exes": find_game_exes(ep.path),
                                "local_size_gb": bytes_to_gb(ep_bytes),
                            }
                        )
                    collection_bytes += nested_bytes
                else:
                    sub_bytes = calc_dir_size_bytes(sub_path)
                    collection_bytes += sub_bytes
                    if IGNORED_COLLECTION_SUBDIR_RE.search(sub_name):
                        continue
                    child_items.append(
                        {
                            "romaji_key": sub_name,
                            "local_rel_path": f"{name}/{sub_name}",
                            "parent_pack": name,
                            "local_exes": find_game_exes(sub_path),
                            "local_size_gb": bytes_to_gb(sub_bytes),
                        }
                    )

            items.append(
                {
                    "romaji_key": name,
                    "local_rel_path": name,
                    "parent_pack": "",
                    "local_exes": find_game_exes(full_path),
                    "local_size_gb": bytes_to_gb(collection_bytes),
                }
            )
            items.extend(child_items)
        else:
            size_bytes = calc_dir_size_bytes(full_path)
            items.append(
                {
                    "romaji_key": name,
                    "local_rel_path": name,
                    "parent_pack": "",
                    "local_exes": find_game_exes(full_path),
                    "local_size_gb": bytes_to_gb(size_bytes),
                }
            )

    return {
        "local_root": root,
        "items": items,
    }


def sync_to_server(server_url: str | None = None) -> dict[str, Any]:
    cfg = get_config()
    target_url = (server_url or cfg.get("server_url") or "").strip().rstrip("/")
    payload = scan_local_games(cfg["local_root"])
    count = len(payload["items"])

    if not target_url:
        return {
            "ok": False,
            "error": "未配置 server_url",
            "scanned_count": count,
            "server_url": "",
        }

    ok, status_code, parsed, err_msg = _post_to_server("/api/local/sync", payload, server_url=target_url, timeout=20.0)
    if ok:
        LOG.info("Synced %d local entries to %s/api/local/sync (HTTP %s)", count, target_url, status_code)
        return {
            "ok": True,
            "synced_count": count,
            "server_url": target_url,
            "local_root": payload["local_root"],
            "status_code": status_code,
            "server_response": parsed,
        }
    LOG.warning("Sync failed to %s/api/local/sync: %s", target_url, err_msg)
    out: dict[str, Any] = {
        "ok": False,
        "error": err_msg,
        "scanned_count": count,
        "server_url": target_url,
    }
    if status_code:
        out["status_code"] = status_code
    return out


# ---------------------------------------------------------------------------
# Feature 2: Cross-Directory Save Data Discovery, Backup & Restore
# ---------------------------------------------------------------------------

def safe_save_key(romaji_key: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", (romaji_key or "").strip()).strip("_")
    if not cleaned or cleaned in (".", "..") or all(ch == "." for ch in cleaned):
        return "unnamed_game"
    return cleaned


def _is_save_file_excluded(filename: str, size_bytes: int) -> bool:
    low = filename.lower()
    if size_bytes > SAVE_MAX_FILE_BYTES:
        return True
    if low == "_save_rollback.zip":
        return True
    # Majiro font caches
    if low.startswith("fc_") and low.endswith(".fcd"):
        return True
    # Crash logs
    if low.endswith("-up.txt"):
        return True
    # Engine archives & binaries
    ext = os.path.splitext(low)[1]
    if ext in SAVE_EXCLUDED_EXTS:
        return True
    if re.search(r"\.pfs\.\d+$", low):
        return True
    return False


def _collect_files_under_root(
    scan_dir: str,
    base_dir: str,
    logical_root: str,
    sub_dir: str,
    seen: set[tuple[str, str]],
    out: list[dict[str, Any]],
) -> None:
    base_real = os.path.realpath(base_dir)
    for root, dirs, files in os.walk(scan_dir, followlinks=False):
        # Prune symlinked subdirectories
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for fname in files:
            full_path = os.path.join(root, fname)
            try:
                if os.path.islink(full_path):
                    continue
                st = os.stat(full_path, follow_symlinks=False)
                if not stat.S_ISREG(st.st_mode):
                    continue
                if _is_save_file_excluded(fname, st.st_size):
                    continue
                rel = os.path.relpath(full_path, base_real).replace("\\", "/")
                if rel.startswith("../") or rel == "..":
                    continue
                dedup_key = (logical_root, os.path.normcase(rel))
                if dedup_key in seen:
                    continue
                seen.add(dedup_key)
                out.append(
                    {
                        "logical_root": logical_root,
                        "sub_dir": sub_dir,
                        "rel_path": rel,
                        "abs_path": full_path,
                        "size": int(st.st_size),
                        "mtime": float(st.st_mtime),
                    }
                )
            except OSError:
                continue


def discover_save_roots(local_rel_path: str, romaji_key: str = "") -> list[dict[str, Any]]:
    """Discover save files inside game_dir and matching external AppData RenPy/LocalLow folders."""
    cfg = get_config()
    game_dir = safe_resolve_local(cfg["local_root"], local_rel_path, allow_equal=False)
    if not os.path.isdir(game_dir):
        raise FileNotFoundError(f"游戏目录不存在：{game_dir}")

    results: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    # 1. Scan inside game_dir: depth 1 & depth 2 known save subdirs + root-level save files
    depth1_save_names = {"savedata", "save", "saves", "userdata"}
    depth2_save_pairs = {
        ("data", "save"),
        ("data", "savedata"),
        ("game", "saves"),
        ("game", "save"),
        ("game", "savedata"),
        ("www", "save"),
    }

    try:
        with os.scandir(game_dir) as it:
            top_entries = list(it)
    except OSError:
        top_entries = []

    for entry in top_entries:
        try:
            if entry.is_symlink():
                continue
            if entry.is_file(follow_symlinks=False):
                ext = os.path.splitext(entry.name)[1].lower()
                if ext in SAVE_ROOT_FILE_EXTS:
                    st = entry.stat(follow_symlinks=False)
                    if not _is_save_file_excluded(entry.name, st.st_size):
                        rel = entry.name
                        dedup_key = ("game_dir", os.path.normcase(rel))
                        if dedup_key not in seen:
                            seen.add(dedup_key)
                            results.append(
                                {
                                    "logical_root": "game_dir",
                                    "sub_dir": "",
                                    "rel_path": rel,
                                    "abs_path": entry.path,
                                    "size": int(st.st_size),
                                    "mtime": float(st.st_mtime),
                                }
                            )
            elif entry.is_dir(follow_symlinks=False):
                d1_low = entry.name.lower()
                if d1_low in depth1_save_names:
                    _collect_files_under_root(entry.path, game_dir, "game_dir", "", seen, results)
                else:
                    # Inspect depth 2 subdirs (e.g. data/save, game/saves, www/save, <Sub>_Data/SaveData)
                    try:
                        with os.scandir(entry.path) as sub_it:
                            sub_entries = list(sub_it)
                    except OSError:
                        sub_entries = []
                    for sub in sub_entries:
                        try:
                            if sub.is_symlink() or not sub.is_dir(follow_symlinks=False):
                                continue
                            d2_low = sub.name.lower()
                            if (d1_low, d2_low) in depth2_save_pairs or (
                                d1_low.endswith("_data") and d2_low in ("savedata", "save", "saves")
                            ):
                                _collect_files_under_root(sub.path, game_dir, "game_dir", "", seen, results)
                        except OSError:
                            continue
        except OSError:
            continue

    # 2. Candidate stems for external Windows save directories
    candidate_stems: set[str] = set()
    base_name = os.path.basename(game_dir)
    if len(base_name) >= 4 and base_name.lower() not in GENERIC_SAVE_STEMS:
        candidate_stems.add(base_name.lower())

    for rel_exe in find_game_exes(game_dir, max_depth=2):
        exe_stem = os.path.splitext(os.path.basename(rel_exe))[0].strip()
        if len(exe_stem) >= 4 and exe_stem.lower() not in GENERIC_SAVE_STEMS:
            candidate_stems.add(exe_stem.lower())

    if candidate_stems:
        # 2a. %APPDATA%\RenPy\<stem>
        appdata = os.environ.get("APPDATA", "")
        renpy_root = os.path.join(appdata, "RenPy") if appdata else ""
        if renpy_root and os.path.isdir(renpy_root):
            try:
                with os.scandir(renpy_root) as it:
                    for entry in it:
                        try:
                            if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                                continue
                            if entry.name.lower() in candidate_stems:
                                _collect_files_under_root(
                                    entry.path,
                                    renpy_root,
                                    "appdata_renpy",
                                    entry.name,
                                    seen,
                                    results,
                                )
                        except OSError:
                            continue
            except OSError:
                pass

        # 2b. %USERPROFILE%\AppData\LocalLow\<company>\<stem>
        userprofile = os.environ.get("USERPROFILE", "")
        locallow_root = os.path.join(userprofile, "AppData", "LocalLow") if userprofile else ""
        if locallow_root and os.path.isdir(locallow_root):
            try:
                with os.scandir(locallow_root) as comp_it:
                    for comp in comp_it:
                        try:
                            if comp.is_symlink() or not comp.is_dir(follow_symlinks=False):
                                continue
                            with os.scandir(comp.path) as prod_it:
                                for prod in prod_it:
                                    try:
                                        if prod.is_symlink() or not prod.is_dir(follow_symlinks=False):
                                            continue
                                        if prod.name.lower() in candidate_stems:
                                            _collect_files_under_root(
                                                prod.path,
                                                locallow_root,
                                                "appdata_locallow",
                                                f"{comp.name}/{prod.name}",
                                                seen,
                                                results,
                                            )
                                    except OSError:
                                        continue
                        except OSError:
                            continue
            except OSError:
                pass

    results.sort(key=lambda item: (item["logical_root"], item["rel_path"].lower()))
    return results


def _compute_saves_fingerprint(files: list[dict[str, Any]]) -> str:
    rows = sorted(
        (f["logical_root"], f["rel_path"], int(f["size"]), int(f["mtime"]))
        for f in files
    )
    raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _write_save_zip(
    zip_dest_path: str,
    files: list[dict[str, Any]],
    manifest: dict[str, Any],
) -> None:
    tmp_path = zip_dest_path + ".part"
    try:
        with zipfile.ZipFile(
            tmp_path,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=6,
            allowZip64=True,
        ) as zf:
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
            for f in files:
                arc_path = f"files/{f['logical_root']}/{f['rel_path']}"
                zf.write(f["abs_path"], arc_path)
        os.replace(tmp_path, zip_dest_path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise


def backup_game_saves(
    local_rel_path: str,
    romaji_key: str = "",
    item_id: int | None = None,
    label: str = "manual",
    skip_if_unchanged: bool = False,
) -> dict[str, Any]:
    """Backup discovered save files for a game to NAS 00_Manager/saves/<safe_save_key>/."""
    cfg = get_config()
    game_dir = safe_resolve_local(cfg["local_root"], local_rel_path, allow_equal=False)
    if not os.path.isdir(game_dir):
        raise FileNotFoundError(f"游戏目录不存在：{game_dir}")

    eff_romaji = (romaji_key or "").strip() or os.path.basename(game_dir)
    save_key = safe_save_key(eff_romaji)
    files = discover_save_roots(local_rel_path, romaji_key=eff_romaji)

    if not files:
        return {
            "ok": True,
            "backed_up": False,
            "file_count": 0,
            "save_key": save_key,
            "message": "未检测到存档文件",
        }

    fingerprint = _compute_saves_fingerprint(files)
    nas_saves_dir = safe_resolve_nas(cfg["nas_smb_root"], f"00_Manager/saves/{save_key}")
    latest_state_path = os.path.join(nas_saves_dir, "latest_state.json")

    if skip_if_unchanged and os.path.isfile(latest_state_path):
        try:
            with open(latest_state_path, "r", encoding="utf-8") as f:
                prev_state = json.load(f)
            if isinstance(prev_state, dict) and prev_state.get("fingerprint") == fingerprint:
                return {
                    "ok": True,
                    "backed_up": False,
                    "skipped": True,
                    "file_count": len(files),
                    "save_key": save_key,
                    "filename": prev_state.get("latest_filename", ""),
                    "message": "存档未发生变化，已跳过重复备份",
                }
        except Exception:
            pass

    os.makedirs(nas_saves_dir, exist_ok=True)
    safe_label = re.sub(r"[^A-Za-z0-9_-]+", "_", (label or "manual").strip()).strip("_") or "manual"
    ts_str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_name = f"{ts_str}_{safe_label}.zip"
    zip_path = os.path.join(nas_saves_dir, zip_name)
    if os.path.exists(zip_path):
        zip_name = f"{ts_str}_{safe_label}_{uuid.uuid4().hex[:4]}.zip"
        zip_path = os.path.join(nas_saves_dir, zip_name)

    now_iso = _now_iso()
    manifest = {
        "version": 1,
        "created_at": now_iso,
        "romaji_key": eff_romaji,
        "save_key": save_key,
        "local_rel_path": local_rel_path.replace("\\", "/"),
        "item_id": item_id,
        "label": safe_label,
        "fingerprint": fingerprint,
        "files": [
            {
                "logical_root": f["logical_root"],
                "sub_dir": f["sub_dir"],
                "rel_path": f["rel_path"],
                "archive_path": f"files/{f['logical_root']}/{f['rel_path']}",
                "size": f["size"],
                "mtime": f["mtime"],
            }
            for f in files
        ],
    }

    _write_save_zip(zip_path, files, manifest)

    # Update latest_state.json atomically
    state_tmp = latest_state_path + ".tmp"
    try:
        with open(state_tmp, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "fingerprint": fingerprint,
                    "latest_filename": zip_name,
                    "updated_at": now_iso,
                    "file_count": len(files),
                    "label": safe_label,
                },
                f,
                ensure_ascii=False,
                indent=2,
            )
        os.replace(state_tmp, latest_state_path)
    except OSError as exc:
        LOG.warning("Failed to write latest_state.json: %s", exc)
        try:
            if os.path.exists(state_tmp):
                os.remove(state_tmp)
        except OSError:
            pass

    # Prune old snapshots beyond newest SAVE_MAX_SNAPSHOTS
    try:
        zips: list[tuple[float, str, str]] = []
        with os.scandir(nas_saves_dir) as it:
            for entry in it:
                if entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(".zip"):
                    try:
                        zips.append((entry.stat(follow_symlinks=False).st_mtime, entry.name, entry.path))
                    except OSError:
                        pass
        zips.sort(key=lambda t: (t[0], t[1]), reverse=True)
        for _mt, _nm, old_path in zips[SAVE_MAX_SNAPSHOTS:]:
            try:
                os.remove(old_path)
            except OSError:
                pass
    except OSError:
        pass

    zip_size = os.path.getsize(zip_path)
    size_kb = round(zip_size / 1024.0, 1)
    nas_rel_path = f"00_Manager/saves/{save_key}/{zip_name}"

    LOG.info("Backed up %d save files for %s -> %s (%.1f KB)", len(files), eff_romaji, nas_rel_path, size_kb)

    # Notify GalVault Server (non-fatal)
    _post_to_server(
        "/api/saves/notify",
        {
            "item_id": item_id,
            "romaji_key": eff_romaji,
            "save_key": save_key,
            "local_rel_path": local_rel_path.replace("\\", "/"),
            "filename": zip_name,
            "nas_rel_path": nas_rel_path,
            "label": safe_label,
            "file_count": len(files),
            "size_kb": size_kb,
            "created_at": now_iso,
        },
        timeout=10.0,
    )

    return {
        "ok": True,
        "backed_up": True,
        "filename": zip_name,
        "nas_rel_path": nas_rel_path,
        "save_key": save_key,
        "file_count": len(files),
        "size_kb": size_kb,
    }


def restore_game_saves(local_rel_path: str, save_nas_rel_path: str) -> dict[str, Any]:
    """Restore a NAS save snapshot into game_dir and external AppData roots with pre-restore rollback."""
    cfg = get_config()
    game_dir = safe_resolve_local(cfg["local_root"], local_rel_path, allow_equal=False)
    if not os.path.isdir(game_dir):
        raise FileNotFoundError(f"游戏目录不存在：{game_dir}")

    parts = _validate_rel_parts(save_nas_rel_path)
    if len(parts) < 3 or parts[0].lower() != "00_manager" or parts[1].lower() != "saves":
        raise ValueError("存档路径必须位于 00_Manager/saves/ 目录下")

    zip_path = safe_resolve_nas(cfg["nas_smb_root"], save_nas_rel_path)
    if not os.path.isfile(zip_path):
        raise FileNotFoundError(f"NAS 上未找到存档快照：{save_nas_rel_path}")

    # Create quick local safety backup _save_rollback.zip before overwriting existing saves
    rollback_path = os.path.join(game_dir, "_save_rollback.zip")
    rollback_created = False
    try:
        current_files = discover_save_roots(local_rel_path)
        if current_files:
            rb_manifest = {
                "version": 1,
                "created_at": _now_iso(),
                "label": "pre_restore_rollback",
                "local_rel_path": local_rel_path.replace("\\", "/"),
                "files": [
                    {
                        "logical_root": f["logical_root"],
                        "sub_dir": f["sub_dir"],
                        "rel_path": f["rel_path"],
                        "archive_path": f"files/{f['logical_root']}/{f['rel_path']}",
                        "size": f["size"],
                        "mtime": f["mtime"],
                    }
                    for f in current_files
                ],
            }
            _write_save_zip(rollback_path, current_files, rb_manifest)
            rollback_created = True
    except Exception as exc:
        LOG.warning("Pre-restore rollback backup warning: %s", exc)

    appdata = os.environ.get("APPDATA", "")
    userprofile = os.environ.get("USERPROFILE", "")
    root_map: dict[str, str] = {
        "game_dir": game_dir,
        "appdata_renpy": os.path.join(appdata, "RenPy") if appdata else "",
        "appdata_locallow": os.path.join(userprofile, "AppData", "LocalLow") if userprofile else "",
    }

    restored_count = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        if "manifest.json" not in zf.namelist():
            raise ValueError("存档包缺少 manifest.json，无法安全恢复")
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        entries = manifest.get("files")
        if not isinstance(entries, list):
            raise ValueError("存档包 manifest.json 格式无效")

        for item in entries:
            if not isinstance(item, dict):
                continue
            lroot = str(item.get("logical_root") or "")
            rel = str(item.get("rel_path") or "")
            arc = str(item.get("archive_path") or f"files/{lroot}/{rel}")
            if lroot not in root_map or not root_map[lroot]:
                LOG.warning("Skipping save entry with unsupported logical_root=%s", lroot)
                continue
            if not rel:
                continue
            dest_file = safe_resolve_local(root_map[lroot], rel, allow_equal=False)
            if arc not in zf.namelist():
                LOG.warning("Archive missing expected save entry: %s", arc)
                continue
            data = zf.read(arc)
            os.makedirs(os.path.dirname(dest_file), exist_ok=True)
            with open(dest_file, "wb") as out_f:
                out_f.write(data)
            mtime = item.get("mtime")
            if isinstance(mtime, (int, float)) and mtime > 0:
                try:
                    os.utime(dest_file, (mtime, mtime))
                except OSError:
                    pass
            restored_count += 1

    LOG.info("Restored %d save files to %s from %s", restored_count, local_rel_path, save_nas_rel_path)
    return {
        "ok": True,
        "restored_files": restored_count,
        "rollback_backup": rollback_created,
    }


# ---------------------------------------------------------------------------
# Feature 3: Multi-Game Archive Sub-Item Listing
# ---------------------------------------------------------------------------

def _is_secondary_multipart_name(filename_lower: str) -> bool:
    m_rar = re.search(r"\.part(\d+)\.rar$", filename_lower)
    if m_rar and int(m_rar.group(1)) != 1:
        return True
    m_7z = re.search(r"\.7z\.(\d{3})$", filename_lower)
    if m_7z and int(m_7z.group(1)) != 1:
        return True
    if re.search(r"\.(?:r\d{2}|z\d{2})$", filename_lower):
        return True
    return False


def _is_primary_archive_name(filename_lower: str) -> bool:
    if _is_secondary_multipart_name(filename_lower):
        return False
    return any(
        filename_lower.endswith(ext)
        for ext in (".rar", ".7z", ".zip", ".tgz", ".tar.gz", ".7z.001")
    )


def _strip_archive_ext(name: str) -> str:
    return re.sub(
        r"(?:\.part0*1\.rar|\.7z\.001|\.tar\.gz|\.rar|\.7z|\.zip|\.tgz)$",
        "",
        name,
        flags=re.IGNORECASE,
    )


def _multipart_base_key(filename_lower: str) -> str:
    base = re.sub(r"\.part\d+\.rar$", ".rar", filename_lower)
    base = re.sub(r"\.7z\.\d{3}$", ".7z", base)
    return base


def _parse_bz_list_output(text: str) -> list[tuple[str, int, bool]]:
    entries: list[tuple[str, int, bool]] = []
    line_re = re.compile(r"^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\s+(\S+)\s+(\d+)\s+\d+\s+(.+?)\s*$")
    in_table = False
    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r\n")
        if line.startswith("-------------------"):
            if not in_table:
                in_table = True
                continue
            else:
                break
        if not in_table:
            continue
        m = line_re.match(line)
        if not m:
            continue
        attr, size_str, name_raw = m.group(1), m.group(2), m.group(3)
        norm = name_raw.replace("\\", "/").strip("/")
        if not norm:
            continue
        is_dir = ("D" in attr.upper()) or name_raw.endswith(("/", "\\"))
        entries.append((norm, int(size_str), is_dir))
    return entries


def _parse_7z_slt_output(text: str) -> list[tuple[str, int, bool]]:
    entries: list[tuple[str, int, bool]] = []
    cur_path = ""
    cur_size = 0
    cur_dir = False
    in_body = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line == "----------":
            in_body = True
            continue
        if not in_body:
            continue
        if not line:
            if cur_path:
                norm = cur_path.replace("\\", "/").strip("/")
                if norm:
                    entries.append((norm, cur_size, cur_dir))
            cur_path, cur_size, cur_dir = "", 0, False
            continue
        if line.startswith("Path = "):
            cur_path = line[7:]
        elif line.startswith("Size = "):
            try:
                cur_size = int(line[7:] or "0")
            except ValueError:
                cur_size = 0
        elif line.startswith("Folder = "):
            cur_dir = (line[9:].strip() == "+")
        elif line.startswith("Attributes = ") and "D" in line[13:]:
            cur_dir = True
    if cur_path:
        norm = cur_path.replace("\\", "/").strip("/")
        if norm:
            entries.append((norm, cur_size, cur_dir))
    return entries


def _read_archive_entries(archive_path: str, password: str = "") -> list[tuple[str, int, bool]]:
    cfg = get_config()
    bz_path = (cfg.get("bz_path") or "").strip()
    sevenzip_path = (cfg.get("sevenzip_path") or "").strip()

    # Prefer bz.exe l
    if bz_path and os.path.isfile(bz_path):
        cmd = [bz_path, "l"]
        if password:
            cmd.append(f"-p:{password}")
        cmd.append(archive_path)
        res = _run_silent_bytes(cmd)
        if res.returncode == 0:
            entries = _parse_bz_list_output(_decode_console_bytes(res.stdout))
            if entries:
                return entries
        else:
            err_tail = _decode_console_bytes(res.stderr or res.stdout).strip()[-300:]
            LOG.warning("bz.exe l failed for %s (rc=%s): %s", archive_path, res.returncode, err_tail)

    # Fallback: 7z.exe l -slt
    if sevenzip_path and os.path.isfile(sevenzip_path):
        cmd = [sevenzip_path, "l", "-slt"]
        if password:
            cmd.append(f"-p{password}")
        cmd.append(archive_path)
        res = _run_silent_bytes(cmd)
        if res.returncode == 0:
            entries = _parse_7z_slt_output(_decode_console_bytes(res.stdout))
            if entries:
                return entries

    # Fallback: stdlib zipfile for .zip
    if archive_path.lower().endswith(".zip"):
        entries = []
        with zipfile.ZipFile(archive_path, "r") as zf:
            for info in zf.infolist():
                norm = info.filename.replace("\\", "/").strip("/")
                if norm:
                    entries.append((norm, int(info.file_size), info.is_dir()))
        return entries

    raise RuntimeError(f"无法读取归档目录结构：{os.path.basename(archive_path)}（请检查密码或 Bandizip/7-Zip 配置）")


def _group_archive_subitems(entries: list[tuple[str, int, bool]]) -> list[dict[str, Any]]:
    # Normalize & drop macOS junk
    parsed: list[tuple[list[str], int, bool]] = []
    for norm_path, size, is_dir in entries:
        parts = [p for p in norm_path.split("/") if p and p != "."]
        if not parts:
            continue
        if parts[0].lower() in ("__macosx", ".ds_store") or parts[-1].lower() == ".ds_store":
            continue
        parsed.append((parts, size, is_dir))

    if not parsed:
        return []

    # If all significant entries share a single outer root directory, look one level deeper
    prefix: list[str] = []
    for _depth in range(2):
        child_dirs: set[str] = set()
        direct_files: list[tuple[str, int]] = []
        for parts, size, is_dir in parsed:
            if parts[: len(prefix)] != prefix or len(parts) <= len(prefix):
                continue
            seg = parts[len(prefix)]
            if len(parts) == len(prefix) + 1 and not is_dir:
                direct_files.append((seg, size))
            else:
                child_dirs.add(seg)

        # Only unwrap if there is exactly 1 child directory and no big direct files (e.g. no .exe or >5MB archives)
        has_significant_direct = any(
            fn.lower().endswith(".exe") or _is_primary_archive_name(fn.lower()) or sz > 5 * 1024 * 1024
            for fn, sz in direct_files
        )
        if len(child_dirs) == 1 and not has_significant_direct:
            only_dir = next(iter(child_dirs))
            # Peek inside only_dir: make sure it doesn't just contain a single game's direct .exe + resource dirs
            next_prefix = prefix + [only_dir]
            next_dirs: set[str] = set()
            next_exes = 0
            next_archives = 0
            for parts, _size, is_dir in parsed:
                if parts[: len(next_prefix)] != next_prefix or len(parts) <= len(next_prefix):
                    continue
                seg = parts[len(next_prefix)]
                if len(parts) == len(next_prefix) + 1 and not is_dir:
                    if seg.lower().endswith(".exe"):
                        next_exes += 1
                    elif _is_primary_archive_name(seg.lower()):
                        next_archives += 1
                else:
                    if seg.lower() not in SINGLE_GAME_RESOURCE_DIRS and not seg.lower().endswith("_data"):
                        next_dirs.add(seg)
            if (len(next_dirs) + next_archives) >= 1 and next_exes == 0:
                prefix = next_prefix
                continue
        break

    # Aggregate children at `prefix`
    dir_sizes: dict[str, int] = {}
    dir_names: dict[str, str] = {}
    archive_files: dict[str, dict[str, Any]] = {}  # base_key -> info
    extra_multipart_sizes: dict[str, int] = {}

    for parts, size, is_dir in parsed:
        if parts[: len(prefix)] != prefix or len(parts) <= len(prefix):
            continue
        seg = parts[len(prefix)]
        seg_low = seg.lower()

        if len(parts) == len(prefix) + 1 and not is_dir:
            if _is_primary_archive_name(seg_low):
                bkey = _multipart_base_key(seg_low)
                sub_p = "/".join(prefix + [seg])
                archive_files[bkey] = {
                    "name": _strip_archive_ext(seg),
                    "sub_path": sub_p,
                    "size_bytes": size,
                    "is_inner_archive": True,
                }
            elif _is_secondary_multipart_name(seg_low):
                bkey = _multipart_base_key(seg_low)
                extra_multipart_sizes[bkey] = extra_multipart_sizes.get(bkey, 0) + size
        else:
            if seg_low in SINGLE_GAME_RESOURCE_DIRS or seg_low.endswith("_data"):
                continue
            if seg_low not in dir_names:
                dir_names[seg_low] = seg
            dir_sizes[seg_low] = dir_sizes.get(seg_low, 0) + (0 if is_dir else size)

    subitems: list[dict[str, Any]] = []
    for bkey, info in archive_files.items():
        total_b = info["size_bytes"] + extra_multipart_sizes.get(bkey, 0)
        subitems.append(
            {
                "name": info["name"],
                "sub_path": info["sub_path"],
                "size_gb": bytes_to_gb(total_b, 2),
                "is_inner_archive": True,
            }
        )

    for seg_low, orig_name in dir_names.items():
        sub_p = "/".join(prefix + [orig_name])
        subitems.append(
            {
                "name": orig_name,
                "sub_path": sub_p,
                "size_gb": bytes_to_gb(dir_sizes.get(seg_low, 0), 2),
                "is_inner_archive": False,
            }
        )

    subitems.sort(key=lambda item: item["name"].lower())
    return subitems


def list_archive_subitems(
    nas_rel_path: str = "",
    local_rel_path: str = "",
    password: str = "",
) -> dict[str, Any]:
    """List sub-items inside a local multi-archive folder (Case A) or a NAS archive (Case B)."""
    cfg = get_config()
    local_rel = (local_rel_path or "").strip()
    nas_rel = (nas_rel_path or "").strip()

    if local_rel:
        local_target = safe_resolve_local(cfg["local_root"], local_rel, allow_equal=False)
        if os.path.isdir(local_target):
            primary_map: dict[str, dict[str, Any]] = {}
            extra_sizes: dict[str, int] = {}
            with os.scandir(local_target) as it:
                for entry in it:
                    try:
                        if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                            continue
                        fname = entry.name
                        low = fname.lower()
                        sz = entry.stat(follow_symlinks=False).st_size
                        if _is_primary_archive_name(low):
                            bkey = _multipart_base_key(low)
                            primary_map[bkey] = {
                                "name": _strip_archive_ext(fname),
                                "sub_path": fname,
                                "size_bytes": sz,
                                "is_inner_archive": True,
                            }
                        elif _is_secondary_multipart_name(low):
                            bkey = _multipart_base_key(low)
                            extra_sizes[bkey] = extra_sizes.get(bkey, 0) + sz
                    except OSError:
                        continue

            subitems = []
            for bkey, info in primary_map.items():
                total_b = info["size_bytes"] + extra_sizes.get(bkey, 0)
                subitems.append(
                    {
                        "name": info["name"],
                        "sub_path": info["sub_path"],
                        "size_gb": bytes_to_gb(total_b, 2),
                        "is_inner_archive": True,
                    }
                )
            subitems.sort(key=lambda item: item["name"].lower())
            return {
                "ok": True,
                "source": "local",
                "local_rel_path": local_rel.replace("\\", "/"),
                "subitems": subitems,
            }
        elif os.path.isfile(local_target):
            entries = _read_archive_entries(local_target, password=password)
            subitems = _group_archive_subitems(entries)
            return {
                "ok": True,
                "source": "local_archive",
                "local_rel_path": local_rel.replace("\\", "/"),
                "subitems": subitems,
            }
        else:
            raise FileNotFoundError(f"本地路径不存在：{local_target}")

    if nas_rel:
        archive_path = safe_resolve_nas(cfg["nas_smb_root"], nas_rel)
        if not os.path.isfile(archive_path):
            raise FileNotFoundError(f"NAS 上未找到归档文件：{archive_path}")
        entries = _read_archive_entries(archive_path, password=password)
        subitems = _group_archive_subitems(entries)
        return {
            "ok": True,
            "source": "nas",
            "nas_rel_path": nas_rel.replace("\\", "/"),
            "subitems": subitems,
        }

    raise ValueError("必须提供 nas_rel_path 或 local_rel_path")


# ---------------------------------------------------------------------------
# Unified Serial Task Manager: Install (NAS/Local -> Local) & Cold Archive (Local -> NAS)
# ---------------------------------------------------------------------------

def _resolve_extractor(cfg: dict[str, Any]) -> tuple[str, str]:
    """Return ('bz', path) or ('7z', path), preferring Bandizip CLI with 7-Zip fallback."""
    bz_cfg = (cfg.get("bz_path") or "").strip()
    if bz_cfg and os.path.isfile(bz_cfg):
        return ("bz", bz_cfg)
    bz_which = shutil.which("bz")
    if bz_which:
        return ("bz", bz_which)

    sz_cfg = (cfg.get("sevenzip_path") or "").strip()
    if sz_cfg and os.path.isfile(sz_cfg):
        return ("7z", sz_cfg)
    for default_sz in (r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe"):
        if os.path.isfile(default_sz):
            return ("7z", default_sz)
    sz_which = shutil.which("7z")
    if sz_which:
        return ("7z", sz_which)

    raise FileNotFoundError(
        "未找到 Bandizip CLI (bz.exe) 或 7-Zip CLI (7z.exe)，请在 config.json 中配置 bz_path 或 sevenzip_path"
    )


def _find_inner_archive(search_dir: str) -> str | None:
    """Locate inner .7z / .rar / .zip archive extracted from an outer archive."""
    candidates: list[tuple[int, str]] = []
    for root, _dirs, files in os.walk(search_dir):
        for fname in files:
            low = fname.lower()
            if _is_primary_archive_name(low):
                full = os.path.join(root, fname)
                try:
                    size = os.path.getsize(full)
                except OSError:
                    size = 0
                candidates.append((size, full))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def _find_single_tar(search_dir: str) -> str | None:
    tars: list[str] = []
    for root, _dirs, files in os.walk(search_dir):
        for fname in files:
            if fname.lower().endswith(".tar"):
                tars.append(os.path.join(root, fname))
    return tars[0] if len(tars) == 1 else None


def _unwrap_single_subdir(extract_dir: str) -> str:
    """Flatten redundant single-directory wrapper layers (e.g. Chinese wrapper folders)."""
    current = extract_dir
    for _ in range(10):
        try:
            entries = list(os.scandir(current))
        except OSError:
            break
        if len(entries) == 1 and entries[0].is_dir(follow_symlinks=False):
            current = entries[0].path
        else:
            break
    return current


def _is_precompressed_file(filename: str) -> bool:
    low = filename.lower()
    ext = os.path.splitext(low)[1]
    if ext in PRECOMPRESSED_EXTS:
        return True
    if re.search(r"\.pfs\.\d+$", low):
        return True
    return False


class TaskManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._task_order: list[str] = []
        self._queue: queue.Queue[tuple[str, str, dict[str, Any]]] = queue.Queue()
        self._worker = threading.Thread(target=self._worker_loop, name="GalVaultTaskWorker", daemon=True)
        self._worker.start()

    def list_tasks(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            recent_ids = list(reversed(self._task_order[-limit:]))
            return [dict(self._tasks[tid]) for tid in recent_ids if tid in self._tasks]

    def _update_task(
        self,
        task_id: str,
        *,
        status: str | None = None,
        stage: str | None = None,
        message: str | None = None,
        progress: int | None = None,
        error: str | None = None,
    ) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return
            if status is not None:
                task["status"] = status
            if stage is not None:
                task["stage"] = stage
            if message is not None:
                task["message"] = message
            if progress is not None:
                task["progress"] = progress
            if error is not None:
                task["error"] = error
            task["updated_at"] = _now_iso()

    def _check_disk_space(self, local_root: str, archive_size: int) -> None:
        free_bytes = shutil.disk_usage(local_root).free
        required_bytes = max(int(archive_size * 2.5), 10 * (1024 ** 3))
        if free_bytes <= required_bytes:
            free_gb = bytes_to_gb(free_bytes, 1)
            req_gb = bytes_to_gb(required_bytes, 1)
            arch_gb = bytes_to_gb(archive_size, 2)
            raise RuntimeError(
                f"磁盘空间不足：目标盘剩余 {free_gb} GB，安全解压至少需要 {req_gb} GB"
                f"（归档大小 {arch_gb} GB × 2.5 且不少于 10 GB）"
            )

    def _check_archive_space(self, local_root: str, nas_root: str, src_bytes: int) -> None:
        required_bytes = max(int(src_bytes * 1.15), 2 * (1024 ** 3))
        local_free = shutil.disk_usage(local_root).free
        if local_free < required_bytes:
            raise RuntimeError(
                f"本地磁盘空间不足：剩余 {bytes_to_gb(local_free, 1)} GB，打包暂存至少需要 {bytes_to_gb(required_bytes, 1)} GB"
            )
        try:
            nas_free = shutil.disk_usage(nas_root).free
        except OSError as exc:
            raise RuntimeError(f"无法读取 NAS 磁盘空间 ({nas_root})：{exc}") from exc
        if nas_free < required_bytes:
            raise RuntimeError(
                f"NAS 磁盘空间不足：剩余 {bytes_to_gb(nas_free, 1)} GB，冷归档至少需要 {bytes_to_gb(required_bytes, 1)} GB"
            )

    def enqueue(
        self,
        nas_rel_path: str = "",
        target_folder: str = "",
        password: str = "",
        sub_path: str = "",
        local_archive_rel_path: str = "",
        expected_size_gb: float = 0.0,
    ) -> dict[str, Any]:
        cfg = get_config()
        local_root = cfg["local_root"]
        nas_root = cfg["nas_smb_root"]
        if not isinstance(target_folder, str) or not TARGET_FOLDER_RE.match(target_folder):
            raise ValueError("target_folder 只能包含纯英文、数字、下划线、连字符或点 (^[A-Za-z0-9_.-]+$)")
        if target_folder in (".", "..") or target_folder.lower() in IGNORED_TOP_DIRS or target_folder.lower().startswith("_tmp_"):
            raise ValueError(f"非法的目标目录名：{target_folder}")

        dest_dir = safe_resolve_local(local_root, target_folder)
        if os.path.exists(dest_dir):
            raise FileExistsError(f"本地已存在目录 {target_folder}，请勿重复安装")

        clean_local_arc = (local_archive_rel_path or "").strip()
        clean_nas_rel = (nas_rel_path or "").strip()
        clean_sub = ""
        if sub_path and isinstance(sub_path, str) and sub_path.strip():
            clean_sub = "/".join(_validate_rel_parts(sub_path))

        if clean_local_arc:
            archive_path = safe_resolve_local(local_root, clean_local_arc, allow_equal=False)
            if not os.path.isfile(archive_path):
                raise FileNotFoundError(f"本地未找到归档文件：{archive_path}")
            display_source = clean_local_arc.replace("\\", "/")
        elif clean_nas_rel:
            archive_path = safe_resolve_nas(nas_root, clean_nas_rel)
            if not os.path.isfile(archive_path):
                raise FileNotFoundError(f"NAS 上未找到归档文件：{archive_path}")
            display_source = clean_nas_rel.replace("\\", "/")
        else:
            raise ValueError("缺少 nas_rel_path 或 local_archive_rel_path")

        _resolve_extractor(cfg)

        exp_gb = float(expected_size_gb or 0.0)
        if clean_sub and exp_gb > 0:
            check_size = int(exp_gb * (1024 ** 3))
        else:
            check_size = os.path.getsize(archive_path)
        self._check_disk_space(local_root, check_size)

        with self._lock:
            for tid in self._task_order:
                t = self._tasks.get(tid)
                if t and t["status"] in ("queued", "running") and t["target_folder"].lower() == target_folder.lower():
                    raise FileExistsError(f"目录 {target_folder} 已在任务队列中 (task_id={tid})")

            task_id = uuid.uuid4().hex[:12]
            now = _now_iso()
            task = {
                "task_id": task_id,
                "task_type": "install",
                "target_folder": target_folder,
                "nas_rel_path": display_source,
                "status": "queued",
                "stage": "queued",
                "message": "已加入串行解压队列，等待执行...",
                "progress": 0,
                "created_at": now,
                "updated_at": now,
            }
            self._tasks[task_id] = task
            self._task_order.append(task_id)
            if len(self._task_order) > 100:
                old_id = self._task_order.pop(0)
                self._tasks.pop(old_id, None)

        meta = {
            "password": password or "",
            "sub_path": clean_sub,
            "local_archive_rel_path": clean_local_arc,
            "nas_rel_path": clean_nas_rel,
            "expected_size_gb": exp_gb,
        }
        self._queue.put((task_id, "install", meta))
        LOG.info("Queued install task %s: %s (sub=%s) -> %s", task_id, display_source, clean_sub, target_folder)
        return dict(task)

    def enqueue_archive(
        self,
        *,
        local_rel_path: str,
        category: str = "03_Single_Games",
        series_name: str = "",
        parent_pack: str = "",
        archive_name: str = "",
        romaji_key: str = "",
        item_id: int | None = None,
        delete_local: bool = True,
        backup_saves_first: bool = True,
        server_url: str = "",
    ) -> dict[str, Any]:
        cfg = get_config()
        local_root = cfg["local_root"]
        nas_root = cfg["nas_smb_root"]

        if not isinstance(local_rel_path, str) or not local_rel_path.strip():
            raise ValueError("缺少 local_rel_path")

        src_dir = safe_resolve_local(local_root, local_rel_path, allow_equal=False)
        if not os.path.isdir(src_dir):
            raise FileNotFoundError(f"本地游戏目录不存在：{src_dir}")

        norm_local_rel = "/".join(_validate_rel_parts(local_rel_path))
        if _is_game_dir_running(src_dir, norm_local_rel):
            raise RuntimeError(f"游戏 {norm_local_rel} 正在运行中，请先退出游戏后再归档到 NAS")

        eff_cat = (category or "03_Single_Games").strip()
        if eff_cat not in VALID_ARCHIVE_CATEGORIES:
            raise ValueError(f"非法的归档分类：{eff_cat}（仅允许 {', '.join(VALID_ARCHIVE_CATEGORIES)}）")

        eff_romaji = (romaji_key or "").strip() or os.path.basename(src_dir)
        eff_archive = (archive_name or "").strip() or eff_romaji
        if not eff_archive.lower().endswith(".zip"):
            eff_archive += ".zip"
        else:
            eff_archive = eff_archive[:-4] + ".zip"

        if not ARCHIVE_ZIP_NAME_RE.match(eff_archive) or eff_archive.startswith(".") or ".." in eff_archive:
            raise ValueError("archive_name 只能包含纯英文、数字、下划线、连字符或点，并以 .zip 结尾 (^[A-Za-z0-9_.-]+\\.zip$)")

        if eff_cat == "02_Series":
            eff_series = (series_name or parent_pack or eff_romaji or "").strip()
            if not eff_series or not TARGET_FOLDER_RE.match(eff_series) or eff_series in (".", ".."):
                raise ValueError("02_Series 归档必须提供合法的纯英文 series_name (^[A-Za-z0-9_.-]+$)")
            nas_rel_path = f"02_Series/{eff_series}/{eff_archive}"
        else:
            nas_rel_path = f"{eff_cat}/{eff_archive}"

        nas_dest = safe_resolve_nas(nas_root, nas_rel_path)
        if os.path.exists(nas_dest):
            raise FileExistsError(f"NAS 上已存在同名归档文件：{nas_rel_path}")

        src_bytes = calc_dir_size_bytes(src_dir)
        self._check_archive_space(local_root, nas_root, src_bytes)

        with self._lock:
            for tid in self._task_order:
                t = self._tasks.get(tid)
                if t and t["status"] in ("queued", "running"):
                    if t["target_folder"].lower() == norm_local_rel.lower() or t["nas_rel_path"].lower() == nas_rel_path.lower():
                        raise FileExistsError(f"该目录或归档已在任务队列中 (task_id={tid})")

            task_id = uuid.uuid4().hex[:12]
            now = _now_iso()
            task = {
                "task_id": task_id,
                "task_type": "archive",
                "target_folder": norm_local_rel,
                "nas_rel_path": nas_rel_path,
                "status": "queued",
                "stage": "queued",
                "message": "已加入冷归档队列，等待执行...",
                "progress": 0,
                "created_at": now,
                "updated_at": now,
            }
            self._tasks[task_id] = task
            self._task_order.append(task_id)
            if len(self._task_order) > 100:
                old_id = self._task_order.pop(0)
                self._tasks.pop(old_id, None)

        meta = {
            "item_id": item_id,
            "romaji_key": eff_romaji,
            "local_rel_path": norm_local_rel,
            "nas_rel_path": nas_rel_path,
            "archive_name": eff_archive,
            "delete_local": bool(delete_local),
            "backup_saves_first": bool(backup_saves_first),
            "server_url": (server_url or "").strip().rstrip("/"),
        }
        self._queue.put((task_id, "archive", meta))
        LOG.info("Queued archive task %s: %s -> %s (delete_local=%s)", task_id, norm_local_rel, nas_rel_path, delete_local)
        return dict(task)

    def _worker_loop(self) -> None:
        while True:
            task_id, task_type, meta = self._queue.get()
            try:
                if task_type == "archive":
                    self._execute_archive_task(task_id, meta)
                else:
                    self._execute_install_task(task_id, meta)
            except Exception as exc:
                LOG.exception("Unhandled error in task worker for task %s (%s)", task_id, task_type)
                verb = "归档失败" if task_type == "archive" else "安装失败"
                self._update_task(
                    task_id,
                    status="error",
                    stage="error",
                    message=f"{verb}：{exc}",
                    error=str(exc),
                )
            finally:
                self._queue.task_done()

    def _run_extract(
        self,
        extractor: tuple[str, str],
        archive_path: str,
        dest_dir: str,
        password: str,
        sub_path: str = "",
    ) -> None:
        kind, bin_path = extractor
        os.makedirs(dest_dir, exist_ok=True)
        clean_sub = ""
        if sub_path:
            clean_sub = "/".join(_validate_rel_parts(sub_path))

        if kind == "bz":
            cmd = [bin_path, "x", "-aoa", "-y"]
            if clean_sub:
                cmd.append("-r")
            cmd.append(f"-o:{dest_dir}")
            if password:
                cmd.append(f"-p:{password}")
            cmd.append(archive_path)
            tool_label = "Bandizip"
        else:
            cmd = [bin_path, "x", "-aoa", "-y"]
            if clean_sub:
                cmd.append("-r")
            cmd.append(f"-o{dest_dir}")
            cmd.append(f"-p{password}" if password else "-p")
            cmd.append(archive_path)
            tool_label = "7-Zip"

        filter_arg = ""
        if clean_sub:
            low_sub = clean_sub.lower()
            if re.search(r"\.part0*1\.rar$", low_sub):
                filter_arg = re.sub(r"\.part0*1\.rar$", ".part*.rar", clean_sub, flags=re.IGNORECASE)
            elif low_sub.endswith(".7z.001"):
                filter_arg = clean_sub[:-4] + ".*"
            elif _is_primary_archive_name(low_sub):
                filter_arg = clean_sub
            else:
                filter_arg = f"{clean_sub}/*"
            cmd.append(filter_arg)

        res = _run_silent(cmd)
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "").strip()
            tail = detail[-400:] if detail else f"exit code {res.returncode}"
            hint = "（请检查解压密码是否正确）" if password else ""
            raise RuntimeError(f"{tool_label} 解压失败{hint}：{tail}")

        # Fallback if wildcard matched nothing (e.g. sub_path was a single non-archive file)
        if clean_sub and filter_arg.endswith("/*") and not os.listdir(dest_dir):
            retry_cmd = cmd[:-1] + [clean_sub]
            res2 = _run_silent(retry_cmd)
            if res2.returncode != 0:
                detail = (res2.stderr or res2.stdout or "").strip()
                tail = detail[-400:] if detail else f"exit code {res2.returncode}"
                raise RuntimeError(f"{tool_label} 选择性解压失败：{tail}")

    def _extract_tgz_outer(self, archive_path: str, stage_outer: str, extractor: tuple[str, str]) -> str:
        os.makedirs(stage_outer, exist_ok=True)
        tar_exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "tar.exe")
        tar_bin = tar_exe if os.path.isfile(tar_exe) else "tar"

        tar_ok = False
        try:
            res = _run_silent([tar_bin, "-xzf", archive_path, "-C", stage_outer])
            if res.returncode == 0 and os.listdir(stage_outer):
                tar_ok = True
            else:
                LOG.warning(
                    "tar.exe extraction failed (rc=%s), falling back to bz.exe: %s",
                    res.returncode,
                    (res.stderr or res.stdout or "").strip()[:300],
                )
        except OSError as exc:
            LOG.warning("tar.exe unavailable (%s), falling back to bz.exe.", exc)

        if not tar_ok:
            rmtree_force(stage_outer)
            os.makedirs(stage_outer, exist_ok=True)
            self._run_extract(extractor, archive_path, stage_outer, password="")
            if not _find_inner_archive(stage_outer):
                single_tar = _find_single_tar(stage_outer)
                if single_tar:
                    tar_out = os.path.join(stage_outer, "_tar_unpacked")
                    self._run_extract(extractor, single_tar, tar_out, password="")
                    try:
                        os.remove(single_tar)
                    except OSError:
                        pass
                    return tar_out

        return stage_outer

    def _execute_install_task(self, task_id: str, meta: dict[str, Any]) -> None:
        with self._lock:
            task = dict(self._tasks[task_id])

        cfg = get_config()
        local_root = cfg["local_root"]
        nas_root = cfg["nas_smb_root"]
        target_folder = task["target_folder"]
        password = meta.get("password") or ""
        sub_path = meta.get("sub_path") or ""
        local_archive_rel = meta.get("local_archive_rel_path") or ""
        nas_rel_path = meta.get("nas_rel_path") or task["nas_rel_path"]
        expected_size_gb = float(meta.get("expected_size_gb") or 0.0)

        dest_dir = safe_resolve_local(local_root, target_folder)
        if local_archive_rel:
            archive_path = safe_resolve_local(local_root, local_archive_rel, allow_equal=False)
        else:
            archive_path = safe_resolve_nas(nas_root, nas_rel_path)

        self._update_task(
            task_id,
            status="running",
            stage="preparing",
            progress=5,
            message="正在检查归档文件与磁盘空间...",
        )

        if os.path.exists(dest_dir):
            raise FileExistsError(f"目标目录已存在：{target_folder}")
        if not os.path.isfile(archive_path):
            raise FileNotFoundError(f"未找到归档文件：{archive_path}")
        extractor = _resolve_extractor(cfg)

        if sub_path and expected_size_gb > 0:
            check_size = int(expected_size_gb * (1024 ** 3))
        else:
            check_size = os.path.getsize(archive_path)
        self._check_disk_space(local_root, check_size)

        stage_root = os.path.join(local_root, f"_tmp_galvault_{task_id}")
        stage_outer = os.path.join(stage_root, "outer")
        stage_extract = os.path.join(stage_root, "extract")

        try:
            os.makedirs(stage_root, exist_ok=True)
            low_name = archive_path.lower()
            is_tgz = (low_name.endswith(".tgz") or low_name.endswith(".tar.gz")) and not sub_path

            if is_tgz:
                self._update_task(
                    task_id,
                    stage="extracting_outer",
                    progress=20,
                    message="正在解压外层 .tgz 归档...",
                )
                outer_result_dir = self._extract_tgz_outer(archive_path, stage_outer, extractor)
                inner_archive = _find_inner_archive(outer_result_dir)
                if inner_archive:
                    inner_ext = os.path.splitext(inner_archive)[1] or ".7z"
                    msg = (
                        f"正在使用密码解压内层 {inner_ext} 游戏包..."
                        if password
                        else f"正在解压内层 {inner_ext} 游戏包..."
                    )
                    self._update_task(
                        task_id,
                        stage="extracting_inner",
                        progress=55,
                        message=msg,
                    )
                    self._run_extract(extractor, inner_archive, stage_extract, password=password)
                    rmtree_force(stage_outer)
                else:
                    stage_extract = outer_result_dir
            else:
                if sub_path:
                    msg = f"正在从合集归档中按需提取：{os.path.basename(sub_path)}..."
                elif password:
                    msg = "正在使用密码解压游戏归档..."
                else:
                    tool_name = "Bandizip" if extractor[0] == "bz" else "7-Zip"
                    msg = f"正在使用 {tool_name} 解压游戏归档..."
                self._update_task(
                    task_id,
                    stage="extracting",
                    progress=30,
                    message=msg,
                )
                self._run_extract(extractor, archive_path, stage_extract, password=password, sub_path=sub_path)

                # If selective extraction yielded an inner archive file (e.g. .rar/.7z/.zip), unpack it too
                if sub_path and os.path.isdir(stage_extract):
                    if not find_game_exes(stage_extract, max_depth=3):
                        inner_arc = _find_inner_archive(stage_extract)
                        if inner_arc:
                            inner_ext = os.path.splitext(inner_arc)[1] or ".zip"
                            self._update_task(
                                task_id,
                                stage="extracting_inner",
                                progress=60,
                                message=f"正在解压子项内层 {inner_ext} 归档...",
                            )
                            stage_inner = os.path.join(stage_root, "inner_extract")
                            self._run_extract(extractor, inner_arc, stage_inner, password=password)
                            rmtree_force(stage_extract)
                            stage_extract = stage_inner

            self._update_task(
                task_id,
                stage="organizing",
                progress=85,
                message="正在整理纯英文目录结构...",
            )
            if not os.path.isdir(stage_extract) or not os.listdir(stage_extract):
                raise RuntimeError("解压后未发现任何游戏文件")

            content_dir = _unwrap_single_subdir(stage_extract)
            if os.path.exists(dest_dir):
                raise FileExistsError(f"目标目录已存在：{target_folder}")

            shutil.move(content_dir, dest_dir)
            LOG.info("Installed %s (sub=%s) to %s", task["nas_rel_path"], sub_path, dest_dir)
        finally:
            rmtree_force(stage_root)

        self._update_task(
            task_id,
            stage="syncing",
            progress=95,
            message="正在同步本地游戏库至 GalVault 服务器...",
        )
        sync_res = sync_to_server()
        if sync_res.get("ok"):
            done_msg = f"安装完成并已同步：{target_folder}"
        else:
            done_msg = f"安装完成：{target_folder}（自动同步服务端未成功，可稍后手动同步）"

        self._update_task(
            task_id,
            status="done",
            stage="done",
            progress=100,
            message=done_msg,
        )

    def _execute_archive_task(self, task_id: str, meta: dict[str, Any]) -> None:
        cfg = get_config()
        local_root = cfg["local_root"]
        nas_root = cfg["nas_smb_root"]
        bz_path = (cfg.get("bz_path") or "").strip()
        sevenzip_path = (cfg.get("sevenzip_path") or "").strip()

        local_rel_path = meta["local_rel_path"]
        nas_rel_path = meta["nas_rel_path"]
        archive_name = meta["archive_name"]
        romaji_key = meta["romaji_key"]
        item_id = meta.get("item_id")
        delete_local = bool(meta.get("delete_local", True))
        backup_saves_first = bool(meta.get("backup_saves_first", True))
        eff_server_url = meta.get("server_url") or cfg.get("server_url") or ""

        src_dir = safe_resolve_local(local_root, local_rel_path, allow_equal=False)
        nas_dest = safe_resolve_nas(nas_root, nas_rel_path)

        if not os.path.isdir(src_dir):
            raise FileNotFoundError(f"本地游戏目录不存在：{src_dir}")
        if os.path.exists(nas_dest):
            raise FileExistsError(f"NAS 上已存在归档文件：{nas_rel_path}")
        if _is_game_dir_running(src_dir, local_rel_path):
            raise RuntimeError(f"游戏 {local_rel_path} 正在运行中，无法归档")

        # Stage 1: backup_saves (5%)
        self._update_task(
            task_id,
            status="running",
            stage="backup_saves",
            progress=5,
            message="正在归档前备份游戏存档...",
        )
        if backup_saves_first:
            try:
                sb = backup_game_saves(
                    local_rel_path,
                    romaji_key or os.path.basename(src_dir),
                    item_id=item_id,
                    label="pre_archive",
                    skip_if_unchanged=False,
                )
                LOG.info("Pre-archive save backup for %s: %s", local_rel_path, sb.get("message") or sb.get("filename"))
            except Exception as exc:
                LOG.warning("Pre-archive save backup non-fatal error for %s: %s", local_rel_path, exc)

        # Stage 2: packing (10% -> 65%)
        self._update_task(
            task_id,
            stage="packing",
            progress=10,
            message=f"正在扫描并打包为 UTF-8 ZIP ({archive_name})...",
        )

        # Collect files & empty dirs deterministically
        folder_base = os.path.basename(src_dir)
        files_to_pack: list[tuple[str, str, int]] = []  # (abs_path, arcname, size)
        empty_dirs: list[str] = []
        total_src_bytes = 0

        for root, dirs, files in os.walk(src_dir, followlinks=False):
            dirs[:] = [d for d in sorted(dirs) if not os.path.islink(os.path.join(root, d))]
            rel_dir = os.path.relpath(root, src_dir).replace("\\", "/")
            if not dirs and not files:
                if rel_dir == ".":
                    empty_dirs.append(f"{folder_base}/")
                else:
                    empty_dirs.append(f"{folder_base}/{rel_dir}/")
            for fname in sorted(files):
                full_p = os.path.join(root, fname)
                try:
                    if os.path.islink(full_p):
                        continue
                    st = os.stat(full_p, follow_symlinks=False)
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    arc = f"{folder_base}/{fname}" if rel_dir == "." else f"{folder_base}/{rel_dir}/{fname}"
                    files_to_pack.append((full_p, arc, int(st.st_size)))
                    total_src_bytes += int(st.st_size)
                except OSError:
                    continue

        src_file_count = len(files_to_pack)
        self._check_archive_space(local_root, nas_root, total_src_bytes)

        tools_dir = os.path.join(local_root, "_Tools")
        if os.path.isdir(tools_dir):
            stage_dir = os.path.join(tools_dir, f"_stage_pack_{task_id}")
        else:
            stage_dir = os.path.join(local_root, f"_tmp_pack_{task_id}")
        local_zip_path = os.path.join(stage_dir, archive_name)
        nas_part = nas_dest + ".part"

        try:
            os.makedirs(stage_dir, exist_ok=True)
            packed_files = 0
            packed_bytes = 0
            last_report_bytes = 0

            with zipfile.ZipFile(local_zip_path, mode="w", allowZip64=True) as zf:
                for dir_arc in empty_dirs:
                    zf.writestr(dir_arc, b"")

                for full_p, arc, fsize in files_to_pack:
                    if _is_precompressed_file(os.path.basename(full_p)):
                        zf.write(full_p, arc, compress_type=zipfile.ZIP_STORED)
                    else:
                        zf.write(full_p, arc, compress_type=zipfile.ZIP_DEFLATED, compresslevel=5)

                    packed_files += 1
                    packed_bytes += fsize
                    if (packed_files % 50 == 0) or (packed_bytes - last_report_bytes >= 256 * 1024 * 1024):
                        last_report_bytes = packed_bytes
                        frac = (packed_bytes / total_src_bytes) if total_src_bytes > 0 else (packed_files / max(1, src_file_count))
                        prog = 10 + int(min(1.0, frac) * 55)
                        self._update_task(
                            task_id,
                            stage="packing",
                            progress=prog,
                            message=f"正在打包 ({packed_files}/{src_file_count} 文件，{bytes_to_gb(packed_bytes, 2)} GB)...",
                        )

            # Stage 3: uploading (70% -> 85%)
            local_zip_size = os.path.getsize(local_zip_path)
            self._update_task(
                task_id,
                stage="uploading",
                progress=70,
                message=f"正在上传归档到 NAS ({bytes_to_gb(local_zip_size, 2)} GB)...",
            )
            os.makedirs(os.path.dirname(nas_dest), exist_ok=True)
            if os.path.exists(nas_dest):
                raise FileExistsError(f"NAS 上已存在归档文件：{nas_rel_path}")

            copied = 0
            last_upload_report = 0
            chunk_size = 4 * 1024 * 1024
            try:
                with open(local_zip_path, "rb") as src_f, open(nas_part, "wb") as dst_f:
                    while True:
                        buf = src_f.read(chunk_size)
                        if not buf:
                            break
                        dst_f.write(buf)
                        copied += len(buf)
                        if copied - last_upload_report >= 64 * 1024 * 1024:
                            last_upload_report = copied
                            frac = copied / max(1, local_zip_size)
                            prog = 70 + int(min(1.0, frac) * 15)
                            self._update_task(
                                task_id,
                                stage="uploading",
                                progress=prog,
                                message=f"正在上传归档到 NAS ({bytes_to_gb(copied, 2)}/{bytes_to_gb(local_zip_size, 2)} GB)...",
                            )
                os.replace(nas_part, nas_dest)
            except Exception:
                try:
                    if os.path.exists(nas_part):
                        os.remove(nas_part)
                except OSError:
                    pass
                raise
            finally:
                # Immediately remove local staged .zip to reclaim SSD space
                rmtree_force(stage_dir)
        finally:
            rmtree_force(stage_dir)

        # Stage 4: verifying (88% -> 94%) — Triple Integrity Check
        self._update_task(
            task_id,
            stage="verifying",
            progress=88,
            message="正在执行三重完整性校验 (1/3 文件尺寸)...",
        )
        if not os.path.isfile(nas_dest) or os.path.getsize(nas_dest) <= 0:
            raise RuntimeError("校验失败：NAS 归档文件不存在或大小为 0")
        nas_size = os.path.getsize(nas_dest)

        self._update_task(
            task_id,
            stage="verifying",
            progress=90,
            message="正在执行三重完整性校验 (2/3 文件数量核对)...",
        )
        with zipfile.ZipFile(nas_dest, "r") as zf:
            zip_file_count = sum(1 for info in zf.infolist() if not info.is_dir())
        if zip_file_count != src_file_count:
            raise RuntimeError(
                f"校验失败：ZIP 内文件数 ({zip_file_count}) 与源目录文件数 ({src_file_count}) 不一致，已保留本地源目录"
            )

        self._update_task(
            task_id,
            stage="verifying",
            progress=92,
            message="正在执行三重完整性校验 (3/3 CRC 解压测试)...",
        )
        if bz_path and os.path.isfile(bz_path):
            res_t = _run_silent([bz_path, "t", nas_dest])
            if res_t.returncode != 0:
                tail = (res_t.stderr or res_t.stdout or "").strip()[-300:]
                raise RuntimeError(f"Bandizip 完整性校验失败，已保留本地源目录：{tail}")
        elif sevenzip_path and os.path.isfile(sevenzip_path):
            res_t = _run_silent([sevenzip_path, "t", nas_dest])
            if res_t.returncode != 0:
                tail = (res_t.stderr or res_t.stdout or "").strip()[-300:]
                raise RuntimeError(f"7-Zip 完整性校验失败，已保留本地源目录：{tail}")
        else:
            with zipfile.ZipFile(nas_dest, "r") as zf:
                bad_entry = zf.testzip()
            if bad_entry is not None:
                raise RuntimeError(f"ZIP CRC 校验失败（损坏文件：{bad_entry}），已保留本地源目录")

        # Stage 5: cleaning_and_syncing (96% -> 100%)
        deleted_local = False
        if delete_local:
            self._update_task(
                task_id,
                stage="cleaning_and_syncing",
                progress=96,
                message="三重校验通过，正在清理本地目录...",
            )
            if _is_game_dir_running(src_dir, local_rel_path):
                LOG.warning("Skip deleting %s because process started during archive", local_rel_path)
            else:
                rmtree_force(src_dir)
                deleted_local = not os.path.exists(src_dir)

        self._update_task(
            task_id,
            stage="cleaning_and_syncing",
            progress=98,
            message="正在通知 GalVault 服务端更新冷归档记录...",
        )
        ok_srv, _st, _parsed, err_srv = _post_to_server(
            "/api/archive/complete",
            {
                "item_id": item_id,
                "local_rel_path": local_rel_path,
                "romaji_key": romaji_key,
                "nas_rel_path": nas_rel_path,
                "nas_size_gb": bytes_to_gb(nas_size, 2),
                "deleted_local": deleted_local,
            },
            server_url=eff_server_url,
            timeout=15.0,
        )
        if not ok_srv:
            LOG.warning("/api/archive/complete failed (%s), falling back to sync_to_server()", err_srv)
            sync_to_server(eff_server_url)

        suffix = "并已释放本地空间" if deleted_local else "（已保留本地目录）"
        LOG.info("Archived %s -> %s (%.2f GB, deleted_local=%s)", local_rel_path, nas_rel_path, bytes_to_gb(nas_size, 2), deleted_local)
        self._update_task(
            task_id,
            status="done",
            stage="done",
            progress=100,
            message=f"冷归档完成：{nas_rel_path} {suffix}",
        )


InstallManager = TaskManager
INSTALL_MANAGER = TaskManager()


# ---------------------------------------------------------------------------
# Game Launch, Playtime Monitor & Open Directory Actions
# ---------------------------------------------------------------------------

def open_local_dir(local_rel_path: str) -> dict[str, Any]:
    cfg = get_config()
    target_dir = safe_resolve_local(cfg["local_root"], local_rel_path, allow_equal=True)
    if not os.path.isdir(target_dir):
        raise FileNotFoundError(f"目录不存在：{target_dir}")
    subprocess.Popen(["explorer.exe", target_dir])
    return {"ok": True, "opened": target_dir}


def _prelaunch_self_heal(full_exe_path: str) -> list[str]:
    """
    Pre-launch engine guards & self-healing based on verified root causes:
    1. Majiro Engine: if a previous crash dump (<exe>-up.txt) exists, purge corrupted
       savedata/fc_*.fcd font caches (preserving all .sav/.mss user save files).
    2. Artemis Engine: verify contiguous .pfs / .pfs.000 / .pfs.001 split archives.
    """
    notes: list[str] = []
    exe_dir = os.path.dirname(full_exe_path)

    # 1. Majiro font-cache crash recovery
    crash_log = full_exe_path + "-up.txt"
    savedata_dir = os.path.join(exe_dir, "savedata")
    if os.path.isfile(crash_log):
        if os.path.isdir(savedata_dir):
            for fn in os.listdir(savedata_dir):
                if fn.lower().startswith("fc_") and fn.lower().endswith(".fcd"):
                    try:
                        os.remove(os.path.join(savedata_dir, fn))
                        notes.append(f"已自动清理损坏的 Majiro 字体缓存: {fn}")
                    except OSError:
                        pass
        try:
            os.remove(crash_log)
        except OSError:
            pass

    # 2. Artemis .pfs sequence check
    stem = os.path.splitext(os.path.basename(full_exe_path))[0]
    pfs_main = os.path.join(exe_dir, f"{stem}.pfs")
    if os.path.isfile(pfs_main):
        numbered = []
        for fn in os.listdir(exe_dir):
            m = re.match(rf"^{re.escape(stem)}\.pfs\.(\d{{3}})$", fn, re.IGNORECASE)
            if m:
                numbered.append(int(m.group(1)))
        if numbered:
            numbered.sort()
            expected = list(range(numbered[-1] + 1))
            missing = sorted(set(expected) - set(numbered))
            if missing:
                miss_str = ", ".join(f"{stem}.pfs.{idx:03d}" for idx in missing)
                raise FileNotFoundError(f"检测到缺失的 Artemis 资源分卷：{miss_str}")

    return notes


def _monitor_game_session(
    proc: subprocess.Popen[Any],
    target_dir: str,
    local_rel_path: str,
    romaji_key: str,
    item_id: int | None,
    used_le: bool,
    start_ts: float,
) -> None:
    session_key = local_rel_path.replace("\\", "/")
    eff_romaji = romaji_key or os.path.basename(target_dir)
    try:
        proc.wait()
        # If launched via LE/NTLEA wrapper (or launcher spawning a child exe), wait for real game exes inside target_dir
        if used_le:
            if (time.time() - start_ts) < 5.0:
                time.sleep(2.0)
            while _find_pids_under_dir(target_dir):
                time.sleep(3.0)
        else:
            # Also handle launchers that immediately spawn another exe inside target_dir
            if (time.time() - start_ts) < 5.0:
                time.sleep(1.5)
            while _find_pids_under_dir(target_dir):
                time.sleep(3.0)

        elapsed_s = time.time() - start_ts
        LOG.info("Game session ended: %s (elapsed=%.1fs)", session_key, elapsed_s)

        if elapsed_s >= 15.0:
            added_min = max(1, int(round(elapsed_s / 60.0)))
            ok_pt, _st, _parsed, err_pt = _post_to_server(
                "/api/playtime/record",
                {
                    "item_id": item_id,
                    "local_rel_path": session_key,
                    "romaji_key": eff_romaji,
                    "added_minutes": added_min,
                    "played_at": time.time(),
                },
                timeout=10.0,
            )
            if ok_pt:
                LOG.info("Recorded playtime +%d min for %s", added_min, eff_romaji)
            else:
                LOG.warning("Failed to record playtime for %s: %s", eff_romaji, err_pt)

        # Auto save backup on exit (deduplicated via fingerprint)
        try:
            sb = backup_game_saves(
                session_key,
                eff_romaji,
                item_id=item_id,
                label="auto",
                skip_if_unchanged=True,
            )
            if sb.get("backed_up"):
                LOG.info("Auto-backed up saves after exit for %s -> %s", eff_romaji, sb.get("filename"))
        except Exception as exc:
            LOG.warning("Auto-exit save backup failed for %s: %s", eff_romaji, exc)
    except Exception as exc:
        LOG.warning("Game session monitor error for %s: %s", session_key, exc)
    finally:
        with ACTIVE_SESSIONS_LOCK:
            cur = ACTIVE_SESSIONS.get(session_key)
            if cur and cur.get("started_at") == start_ts:
                ACTIVE_SESSIONS.pop(session_key, None)


def launch_local_game(
    local_rel_path: str,
    exe: str | None = None,
    use_le: bool = False,
    item_id: int | None = None,
    romaji_key: str = "",
) -> dict[str, Any]:
    cfg = get_config()
    target_dir = safe_resolve_local(cfg["local_root"], local_rel_path, allow_equal=False)
    if not os.path.isdir(target_dir):
        raise FileNotFoundError(f"游戏目录不存在：{target_dir}")

    if exe and isinstance(exe, str) and exe.strip():
        full_exe_path = safe_resolve_local(target_dir, exe.strip(), allow_equal=False)
        if not os.path.isfile(full_exe_path):
            raise FileNotFoundError(f"指定的可执行文件不存在：{full_exe_path}")
        if not full_exe_path.lower().endswith(".exe"):
            raise ValueError("只能启动 .exe 可执行文件")
    else:
        exes = find_game_exes(target_dir)
        if not exes:
            raise FileNotFoundError(f"在 {local_rel_path} 中未找到可启动的游戏 .exe 文件")
        full_exe_path = safe_resolve_local(target_dir, exes[0], allow_equal=False)

    heal_notes = _prelaunch_self_heal(full_exe_path)

    exe_dir = os.path.dirname(full_exe_path)
    le_proc = (cfg.get("le_proc_path") or "").strip()
    used_le = False
    launch_cwd = exe_dir

    auto_need_le = use_le or os.path.isfile(full_exe_path + ".le.config")

    if auto_need_le and le_proc and os.path.isfile(le_proc):
        le_name = os.path.basename(le_proc).lower()
        if "ntleac" in le_name:
            cmd = [le_proc, full_exe_path, "C932", "L1041"]
            launch_cwd = os.path.dirname(le_proc)
        elif "leproc" in le_name:
            if os.path.isfile(full_exe_path + ".le.config"):
                cmd = [le_proc, "-run", full_exe_path]
            else:
                cmd = [le_proc, full_exe_path]
        else:
            cmd = [le_proc, full_exe_path]
        used_le = True
    else:
        cmd = [full_exe_path]

    LOG.info("Launching game (use_le=%s): %s (cwd=%s)", used_le, cmd, launch_cwd)
    proc = subprocess.Popen(
        cmd,
        cwd=launch_cwd,
        creationflags=CREATE_NEW_PROCESS_GROUP,
    )

    session_key = "/".join(_validate_rel_parts(local_rel_path))
    eff_romaji = (romaji_key or "").strip() or os.path.basename(target_dir)
    start_ts = time.time()
    with ACTIVE_SESSIONS_LOCK:
        ACTIVE_SESSIONS[session_key] = {
            "local_rel_path": session_key,
            "romaji_key": eff_romaji,
            "item_id": item_id,
            "target_dir": target_dir,
            "started_at": start_ts,
            "pid": proc.pid,
        }

    threading.Thread(
        target=_monitor_game_session,
        args=(proc, target_dir, session_key, eff_romaji, item_id, used_le, start_ts),
        name=f"GalVaultPlayMonitor-{eff_romaji[:20]}",
        daemon=True,
    ).start()

    return {"ok": True, "launched": full_exe_path, "used_le": used_le, "notes": heal_notes}


# ---------------------------------------------------------------------------
# Ping & Shared Command Dispatch (HTTP + Relay Bridge)
# ---------------------------------------------------------------------------

def _build_ping_dict() -> dict[str, Any]:
    cfg = get_config()
    free_bytes = shutil.disk_usage(cfg["local_root"]).free if os.path.exists(cfg["local_root"]) else 0
    with ACTIVE_SESSIONS_LOCK:
        playing_list = list(ACTIVE_SESSIONS.keys())
    return {
        "ok": True,
        "version": VERSION,
        "local_root": cfg["local_root"],
        "nas_smb_root": cfg["nas_smb_root"],
        "free_gb": bytes_to_gb(free_bytes, 1),
        "server_url": cfg["server_url"],
        "playing": playing_list,
    }


def _dispatch_post_action(path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if path == "/api/sync":
        req_url = body.get("server_url")
        if isinstance(req_url, str) and req_url.strip():
            save_config({"server_url": req_url.strip().rstrip("/")})
        res = sync_to_server()
        return (200 if res.get("ok") else 502), res

    if path == "/api/open_dir":
        rel = body.get("local_rel_path", "")
        return 200, open_local_dir(rel)

    if path == "/api/launch":
        rel = body.get("local_rel_path")
        if not isinstance(rel, str) or not rel.strip():
            return 400, {"ok": False, "error": "缺少 local_rel_path"}
        item_id_raw = body.get("item_id")
        item_id = int(item_id_raw) if isinstance(item_id_raw, int) and not isinstance(item_id_raw, bool) else None
        return 200, launch_local_game(
            local_rel_path=rel,
            exe=body.get("exe"),
            use_le=bool(body.get("use_le", False)),
            item_id=item_id,
            romaji_key=str(body.get("romaji_key") or ""),
        )

    if path == "/api/install":
        nas_rel = str(body.get("nas_rel_path") or "").strip()
        local_arc_rel = str(body.get("local_archive_rel_path") or "").strip()
        target_folder = body.get("target_folder")
        password = body.get("password") or ""
        sub_path = str(body.get("sub_path") or "").strip()
        expected_size_gb = float(body.get("expected_size_gb") or 0.0)
        if not nas_rel and not local_arc_rel:
            return 400, {"ok": False, "error": "缺少 nas_rel_path 或 local_archive_rel_path"}
        if not isinstance(target_folder, str) or not target_folder.strip():
            return 400, {"ok": False, "error": "缺少 target_folder"}
        task = INSTALL_MANAGER.enqueue(
            nas_rel_path=nas_rel,
            target_folder=target_folder.strip(),
            password=str(password),
            sub_path=sub_path,
            local_archive_rel_path=local_arc_rel,
            expected_size_gb=expected_size_gb,
        )
        return 200, {"ok": True, "task_id": task["task_id"], "task": task}

    if path == "/api/archive_to_nas":
        local_rel = body.get("local_rel_path")
        if not isinstance(local_rel, str) or not local_rel.strip():
            return 400, {"ok": False, "error": "缺少 local_rel_path"}
        item_id_raw = body.get("item_id")
        item_id = int(item_id_raw) if isinstance(item_id_raw, int) and not isinstance(item_id_raw, bool) else None
        task = INSTALL_MANAGER.enqueue_archive(
            local_rel_path=local_rel.strip(),
            category=str(body.get("category") or "03_Single_Games"),
            series_name=str(body.get("series_name") or ""),
            parent_pack=str(body.get("parent_pack") or ""),
            archive_name=str(body.get("archive_name") or ""),
            romaji_key=str(body.get("romaji_key") or ""),
            item_id=item_id,
            delete_local=bool(body.get("delete_local", True)),
            backup_saves_first=bool(body.get("backup_saves_first", True)),
            server_url=str(body.get("server_url") or ""),
        )
        return 200, {"ok": True, "task_id": task["task_id"], "task": task}

    if path == "/api/list_archive":
        res = list_archive_subitems(
            nas_rel_path=str(body.get("nas_rel_path") or ""),
            local_rel_path=str(body.get("local_rel_path") or ""),
            password=str(body.get("password") or ""),
        )
        return 200, res

    if path == "/api/saves/backup":
        local_rel = body.get("local_rel_path")
        if not isinstance(local_rel, str) or not local_rel.strip():
            return 400, {"ok": False, "error": "缺少 local_rel_path"}
        item_id_raw = body.get("item_id")
        item_id = int(item_id_raw) if isinstance(item_id_raw, int) and not isinstance(item_id_raw, bool) else None
        res = backup_game_saves(
            local_rel_path=local_rel.strip(),
            romaji_key=str(body.get("romaji_key") or ""),
            item_id=item_id,
            label=str(body.get("label") or "manual"),
            skip_if_unchanged=bool(body.get("skip_if_unchanged", False)),
        )
        return 200, res

    if path == "/api/saves/restore":
        local_rel = body.get("local_rel_path")
        nas_rel = body.get("nas_rel_path")
        if not isinstance(local_rel, str) or not local_rel.strip():
            return 400, {"ok": False, "error": "缺少 local_rel_path"}
        if not isinstance(nas_rel, str) or not nas_rel.strip():
            return 400, {"ok": False, "error": "缺少 nas_rel_path"}
        res = restore_game_saves(local_rel.strip(), nas_rel.strip())
        return 200, res

    return 404, {"ok": False, "error": f"Unknown endpoint: {path}"}


# ---------------------------------------------------------------------------
# HTTP Server with Private Network Access (PNA) CORS
# ---------------------------------------------------------------------------

class GalVaultHandler(BaseHTTPRequestHandler):
    server_version = f"GalVaultAgent/{VERSION}"

    def log_message(self, format: str, *args: Any) -> None:
        LOG.info("%s - %s", self.client_address[0], format % args)

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Agent-Token")
        self.send_header("Access-Control-Allow-Private-Network", "true")

    def _send_json(self, status: int, data: dict[str, Any]) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> dict[str, Any]:
        length_header = self.headers.get("Content-Length")
        if not length_header:
            return {}
        try:
            length = int(length_header)
        except ValueError as exc:
            raise ValueError("无效的 Content-Length") from exc
        if length == 0:
            return {}
        if length < 0 or length > 1024 * 1024:
            raise ValueError("请求体大小超出限制")
        raw = self.rfile.read(length)
        if not raw.strip():
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"JSON 解析失败：{exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError("请求体必须为 JSON 对象")
        return parsed

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._send_cors_headers()
        self.send_header("Access-Control-Max-Age", "86400")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        try:
            if path == "/api/ping":
                self._send_json(200, _build_ping_dict())
            elif path == "/api/tasks":
                self._send_json(200, {"tasks": INSTALL_MANAGER.list_tasks(limit=20)})
            elif path == "/api/local":
                self._send_json(200, scan_local_games())
            else:
                self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {path}"})
        except Exception as exc:
            LOG.exception("GET %s failed", path)
            self._send_json(500, {"ok": False, "error": str(exc)})

    def do_POST(self) -> None:
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        try:
            status_code, out_data = _dispatch_post_action(path, body)
            self._send_json(status_code, out_data)
        except FileNotFoundError as exc:
            self._send_json(404, {"ok": False, "error": str(exc)})
        except FileExistsError as exc:
            self._send_json(409, {"ok": False, "error": str(exc)})
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
        except RuntimeError as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:
            LOG.exception("POST %s failed", path)
            self._send_json(500, {"ok": False, "error": str(exc)})


def _execute_relayed_command(path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    try:
        return _dispatch_post_action(path, body)
    except FileNotFoundError as exc:
        return 404, {"ok": False, "error": str(exc)}
    except FileExistsError as exc:
        return 409, {"ok": False, "error": str(exc)}
    except Exception as exc:
        return 400, {"ok": False, "error": str(exc)}


def _relay_bridge_loop() -> None:
    """
    Long-poll relay loop connecting outbound to GalVault Server (/api/agent_bridge/poll)
    so LAN HTTP browsers (blocked from 127.0.0.1 by Chromium PNA) and mobile devices
    can interact with this Windows Agent instantaneously.
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    synced_once = False
    while True:
        cfg = get_config()
        srv = (cfg.get("server_url") or "").strip().rstrip("/")
        if not srv:
            time.sleep(3.0)
            continue

        if not synced_once:
            res = sync_to_server(srv)
            if res.get("ok"):
                synced_once = True

        tasks = INSTALL_MANAGER.list_tasks(limit=20)
        has_active = any(t.get("status") in ("running", "queued") for t in tasks)
        wait_s = 1.0 if has_active else 10.0

        payload = {
            "ping": _build_ping_dict(),
            "tasks": tasks,
            "wait_s": wait_s,
        }
        headers = _server_headers(cfg)
        try:
            req = urllib.request.Request(
                f"{srv}/api/agent_bridge/poll",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with opener.open(req, timeout=wait_s + 8.0) as resp:
                resp_data = json.loads(resp.read().decode("utf-8", errors="replace"))
            cmds = resp_data.get("commands") or []
            for cmd in cmds:
                cmd_id = cmd.get("cmd_id")
                cmd_path = cmd.get("path", "")
                cmd_body = cmd.get("body") if isinstance(cmd.get("body"), dict) else {}
                st_code, out_data = _execute_relayed_command(cmd_path, cmd_body)
                if cmd_id:
                    r_req = urllib.request.Request(
                        f"{srv}/api/agent_bridge/result",
                        data=json.dumps(
                            {"cmd_id": cmd_id, "status": st_code, "data": out_data},
                            ensure_ascii=False,
                        ).encode("utf-8"),
                        headers=headers,
                        method="POST",
                    )
                    opener.open(r_req, timeout=10.0).read()
        except Exception:
            time.sleep(3.0)


# ---------------------------------------------------------------------------
# Feature 5b: Native Win32 System Tray Icon (Pure ctypes, Zero Dependencies)
# ---------------------------------------------------------------------------

if os.name == "nt":
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    WM_NULL = 0x0000
    WM_DESTROY = 0x0002
    WM_TIMER = 0x0113
    WM_USER = 0x0400
    WM_TRAYICON = WM_USER + 20
    WM_LBUTTONDBLCLK = 0x0203
    WM_RBUTTONUP = 0x0205
    WM_CONTEXTMENU = 0x007B

    NIM_ADD = 0x00000000
    NIM_MODIFY = 0x00000001
    NIM_DELETE = 0x00000002
    NIF_MESSAGE = 0x00000001
    NIF_ICON = 0x00000002
    NIF_TIP = 0x00000004

    MF_STRING = 0x00000000
    MF_SEPARATOR = 0x00000800
    TPM_LEFTBUTTON = 0x0000
    TPM_RIGHTALIGN = 0x0008
    TPM_BOTTOMALIGN = 0x0020
    TPM_RETURNCMD = 0x0100

    IDI_APPLICATION = 32512
    DIB_RGB_COLORS = 0
    BI_RGB = 0

    MENU_OPEN_WEB = 1001
    MENU_OPEN_LOCAL = 1002
    MENU_SYNC_NOW = 1003
    MENU_OPEN_LOG = 1004
    MENU_EXIT = 1005

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uTimeoutOrVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", GUID),
            ("hBalloonIcon", wintypes.HICON),
        ]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [
            ("bmiHeader", BITMAPINFOHEADER),
            ("bmiColors", wintypes.DWORD * 3),
        ]

    class ICONINFO(ctypes.Structure):
        _fields_ = [
            ("fIcon", wintypes.BOOL),
            ("xHotspot", wintypes.DWORD),
            ("yHotspot", wintypes.DWORD),
            ("hbmMask", wintypes.HBITMAP),
            ("hbmColor", wintypes.HBITMAP),
        ]

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    _user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    _user32.RegisterClassExW.restype = wintypes.ATOM
    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.DefWindowProcW.restype = LRESULT
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.DestroyWindow.restype = wintypes.BOOL
    _user32.PostQuitMessage.argtypes = [ctypes.c_int]
    _user32.PostQuitMessage.restype = None
    _user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    _user32.GetMessageW.restype = wintypes.BOOL
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.TranslateMessage.restype = wintypes.BOOL
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.DispatchMessageW.restype = LRESULT
    _user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.PostMessageW.restype = wintypes.BOOL
    _user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
    _user32.SetTimer.restype = ctypes.c_size_t
    _user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
    _user32.KillTimer.restype = wintypes.BOOL
    _user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
    _user32.LoadIconW.restype = wintypes.HICON
    _user32.CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
    _user32.CreateIconIndirect.restype = wintypes.HICON
    _user32.DestroyIcon.argtypes = [wintypes.HICON]
    _user32.DestroyIcon.restype = wintypes.BOOL
    _user32.CreatePopupMenu.argtypes = []
    _user32.CreatePopupMenu.restype = wintypes.HMENU
    _user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    _user32.AppendMenuW.restype = wintypes.BOOL
    _user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
    ]
    _user32.TrackPopupMenu.restype = wintypes.BOOL
    _user32.DestroyMenu.argtypes = [wintypes.HMENU]
    _user32.DestroyMenu.restype = wintypes.BOOL
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    _user32.RegisterWindowMessageW.restype = wintypes.UINT
    _user32.GetDC.argtypes = [wintypes.HWND]
    _user32.GetDC.restype = wintypes.HDC
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _user32.ReleaseDC.restype = ctypes.c_int

    _gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
    ]
    _gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    _gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT, ctypes.c_void_p]
    _gdi32.CreateBitmap.restype = wintypes.HBITMAP
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteObject.restype = wintypes.BOOL

    _shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    _shell32.Shell_NotifyIconW.restype = wintypes.BOOL


def _create_galvault_hicon() -> Any:
    """Render a crisp 32x32 indigo/emerald rounded-square 'G' HICON via pure Win32 GDI."""
    if os.name != "nt":
        return None
    w, h = 32, 32
    pixels = bytearray(w * h * 4)  # BGRA

    # Simple 7x9 bitmap glyph for 'G', scaled 2x centered inside 32x32
    glyph = [
        " 11111 ",
        "11   11",
        "11     ",
        "11     ",
        "11 1111",
        "11   11",
        "11   11",
        "11   11",
        " 11111 ",
    ]
    gx0, gy0 = 9, 7  # 7*2=14 -> 9..23, 9*2=18 -> 7..25

    for y in range(h):
        for x in range(w):
            # Rounded corner radius 6
            dx = 0
            dy = 0
            if x < 6:
                dx = 6 - x
            elif x >= w - 6:
                dx = x - (w - 7)
            if y < 6:
                dy = 6 - y
            elif y >= h - 6:
                dy = y - (h - 7)
            if dx * dx + dy * dy > 36:
                continue  # transparent (BGRA=0,0,0,0)

            # Gradient from indigo (#4f46e5) top-left to emerald (#10b981) bottom-right
            t = (x + y) / float(w + h - 2)
            r = int(0x4F * (1.0 - t) + 0x10 * t)
            g = int(0x46 * (1.0 - t) + 0xB9 * t)
            b = int(0xE5 * (1.0 - t) + 0x81 * t)
            a = 255

            # Check white 'G' glyph
            if gx0 <= x < gx0 + 14 and gy0 <= y < gy0 + 18:
                ch = glyph[(y - gy0) // 2][(x - gx0) // 2]
                if ch == "1":
                    r, g, b, a = 255, 255, 255, 255

            idx = (y * w + x) * 4
            pixels[idx] = b
            pixels[idx + 1] = g
            pixels[idx + 2] = r
            pixels[idx + 3] = a

    hdc = _user32.GetDC(None)
    hbm_color = None
    hbm_mask = None
    try:
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB

        bits_ptr = ctypes.c_void_p()
        hbm_color = _gdi32.CreateDIBSection(hdc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits_ptr), None, 0)
        if not hbm_color or not bits_ptr.value:
            return None

        raw_buf = (ctypes.c_ubyte * len(pixels)).from_buffer(pixels)
        ctypes.memmove(bits_ptr.value, raw_buf, len(pixels))

        hbm_mask = _gdi32.CreateBitmap(w, h, 1, 1, None)
        if not hbm_mask:
            return None

        ii = ICONINFO()
        ii.fIcon = True
        ii.xHotspot = 0
        ii.yHotspot = 0
        ii.hbmMask = hbm_mask
        ii.hbmColor = hbm_color
        hicon = _user32.CreateIconIndirect(ctypes.byref(ii))
        return hicon or None
    except Exception:
        return None
    finally:
        if hbm_color:
            _gdi32.DeleteObject(hbm_color)
        if hbm_mask:
            _gdi32.DeleteObject(hbm_mask)
        if hdc:
            _user32.ReleaseDC(None, hdc)


def _build_tray_tooltip() -> str:
    try:
        tasks = INSTALL_MANAGER.list_tasks(limit=5)
        running = next((t for t in tasks if t.get("status") == "running"), None)
        if running:
            kind = "冷归档" if running.get("task_type") == "archive" else "解压安装"
            tip = f"GalVault 本机助手 v1.2 | 任务执行中: {kind} {running.get('target_folder', '')} ({running.get('progress', 0)}%)"
            return tip[:120]

        with ACTIVE_SESSIONS_LOCK:
            playing = [info.get("romaji_key") or k for k, info in ACTIVE_SESSIONS.items()]
        if playing:
            tip = f"GalVault 本机助手 v1.2 | 游玩中: {', '.join(playing)}"
            return tip[:120]

        cfg = get_config()
        free_bytes = shutil.disk_usage(cfg["local_root"]).free if os.path.exists(cfg["local_root"]) else 0
        free_gb = int(round(free_bytes / (1024 ** 3)))
        return f"GalVault 本机助手 v1.2 | 在线 · 剩余 {free_gb}GB"[:120]
    except Exception:
        return f"GalVault 本机助手 v{VERSION}"


class Win32TrayController:
    def __init__(self) -> None:
        self._hwnd: Any = None
        self._hicon: Any = None
        self._custom_icon = False
        self._wndproc: Any = None
        self._wm_taskbar_created: int = 0
        self._nid: Any = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if os.name != "nt":
            return
        self._thread = threading.Thread(target=self._run, name="GalVaultTrayThread", daemon=True)
        self._thread.start()

    def _make_nid(self) -> Any:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self._hicon
        nid.szTip = _build_tray_tooltip()
        return nid

    def _update_tooltip(self) -> None:
        if not self._hwnd or not self._hicon:
            return
        try:
            nid = self._make_nid()
            _shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass

    def _open_web(self) -> None:
        url = (get_config().get("server_url") or "http://127.0.0.1:8899").strip()
        try:
            os.startfile(url)  # type: ignore[attr-defined]
        except Exception:
            try:
                webbrowser.open(url)
            except Exception:
                pass

    def _open_log(self) -> None:
        try:
            if not os.path.exists(LOG_PATH):
                with open(LOG_PATH, "a", encoding="utf-8"):
                    pass
            subprocess.Popen(["notepad.exe", LOG_PATH])
        except Exception:
            try:
                os.startfile(LOG_PATH)  # type: ignore[attr-defined]
            except Exception:
                pass

    def _show_context_menu(self) -> None:
        self._update_tooltip()
        hmenu = _user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            _user32.AppendMenuW(hmenu, MF_STRING, MENU_OPEN_WEB, "🌐 打开 GalVault 海报墙")
            _user32.AppendMenuW(hmenu, MF_STRING, MENU_OPEN_LOCAL, "📂 打开本地游戏目录")
            _user32.AppendMenuW(hmenu, MF_STRING, MENU_SYNC_NOW, "🔄 立即同步本机清单到 NAS")
            _user32.AppendMenuW(hmenu, MF_STRING, MENU_OPEN_LOG, "📋 查看运行日志 (agent.log)")
            _user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(hmenu, MF_STRING, MENU_EXIT, "❌ 退出本机助手")

            pt = wintypes.POINT()
            _user32.GetCursorPos(ctypes.byref(pt))
            _user32.SetForegroundWindow(self._hwnd)
            cmd = _user32.TrackPopupMenu(
                hmenu,
                TPM_RIGHTALIGN | TPM_BOTTOMALIGN | TPM_RETURNCMD | TPM_LEFTBUTTON,
                pt.x,
                pt.y,
                0,
                self._hwnd,
                None,
            )
            _user32.PostMessageW(self._hwnd, WM_NULL, 0, 0)
        finally:
            _user32.DestroyMenu(hmenu)

        if cmd == MENU_OPEN_WEB:
            self._open_web()
        elif cmd == MENU_OPEN_LOCAL:
            try:
                open_local_dir("")
            except Exception as exc:
                LOG.warning("Tray open_local_dir failed: %s", exc)
        elif cmd == MENU_SYNC_NOW:
            threading.Thread(target=sync_to_server, name="GalVaultTraySync", daemon=True).start()
        elif cmd == MENU_OPEN_LOG:
            self._open_log()
        elif cmd == MENU_EXIT:
            LOG.info("Exit requested from system tray menu.")
            self.cleanup()
            os._exit(0)

    def cleanup(self) -> None:
        try:
            if self._hwnd:
                nid = NOTIFYICONDATAW()
                nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                nid.hWnd = self._hwnd
                nid.uID = 1
                _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                _user32.KillTimer(self._hwnd, 1)
        except Exception:
            pass
        try:
            if self._hicon and self._custom_icon:
                _user32.DestroyIcon(self._hicon)
                self._hicon = None
        except Exception:
            pass

    def _run(self) -> None:
        try:
            hinst = _kernel32.GetModuleHandleW(None)
            self._wm_taskbar_created = int(_user32.RegisterWindowMessageW("TaskbarCreated"))
            cls_name = f"GalVaultTrayWindow_{os.getpid()}"

            def _wnd_proc(hwnd: Any, msg: int, wparam: int, lparam: int) -> int:
                try:
                    if msg == WM_TRAYICON:
                        ev = lparam & 0xFFFF
                        if ev == WM_LBUTTONDBLCLK:
                            self._open_web()
                            return 0
                        if ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                            self._show_context_menu()
                            return 0
                    elif msg == WM_TIMER:
                        self._update_tooltip()
                        return 0
                    elif self._wm_taskbar_created and msg == self._wm_taskbar_created:
                        nid = self._make_nid()
                        _shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
                        return 0
                    elif msg == WM_DESTROY:
                        self.cleanup()
                        _user32.PostQuitMessage(0)
                        return 0
                except Exception as exc:
                    LOG.debug("Tray WndProc error: %s", exc)
                return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            self._wndproc = WNDPROC(_wnd_proc)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._wndproc
            wc.hInstance = hinst
            wc.lpszClassName = cls_name

            if not _user32.RegisterClassExW(ctypes.byref(wc)):
                LOG.warning("Tray RegisterClassExW failed (err=%d); continuing headless.", ctypes.get_last_error())
                return

            hwnd = _user32.CreateWindowExW(0, cls_name, "GalVault Agent Tray", 0, 0, 0, 0, 0, None, None, hinst, None)
            if not hwnd:
                LOG.warning("Tray CreateWindowExW failed (err=%d); continuing headless.", ctypes.get_last_error())
                return
            self._hwnd = hwnd

            hicon = _create_galvault_hicon()
            if hicon:
                self._hicon = hicon
                self._custom_icon = True
            else:
                self._hicon = _user32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wintypes.LPCWSTR))
                self._custom_icon = False

            nid = self._make_nid()
            if not _shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
                LOG.warning("Tray Shell_NotifyIconW(NIM_ADD) failed; continuing headless.")
                return

            _user32.SetTimer(hwnd, 1, 15000, None)
            LOG.info("Win32 system tray icon initialized.")

            msg = wintypes.MSG()
            while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:
            LOG.warning("Win32 tray subsystem disabled due to error: %s", exc)


TRAY_CONTROLLER = Win32TrayController()


def run_server() -> None:
    cfg = load_config(create_if_missing=True)
    host = cfg["host"]
    port = int(cfg["port"])

    server = ThreadingHTTPServer((host, port), GalVaultHandler)
    LOG.info("GalVault Local Agent v%s listening on http://%s:%d", VERSION, host, port)
    LOG.info("Local root: %s | NAS root: %s | Server: %s", cfg["local_root"], cfg["nas_smb_root"], cfg["server_url"])

    threading.Thread(target=_relay_bridge_loop, name="GalVaultRelayBridge", daemon=True).start()

    no_tray = ("--no-tray" in sys.argv) or (not bool(cfg.get("enable_tray", True))) or (os.name != "nt")
    if not no_tray:
        TRAY_CONTROLLER.start()
    else:
        LOG.info("System tray icon skipped (--no-tray or enable_tray=false).")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOG.info("GalVault Local Agent shutting down...")
    finally:
        TRAY_CONTROLLER.cleanup()
        server.server_close()


if __name__ == "__main__":
    run_server()
