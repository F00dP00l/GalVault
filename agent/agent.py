#!/usr/bin/env python3
"""
GalVault Local Agent (Windows)
Pure Python 3.10+ standard-library HTTP helper agent for local visual novel libraries.

Features:
- Automatic local library scanning with structural collection detection
- Bandizip / 7-Zip / built-in tar.exe serial extraction with disk-space guard
- Pure ASCII destination folder enforcement & redundant wrapper flattening
- Pre-launch self-healing (Majiro font-cache crash recovery, Artemis .pfs integrity check)
- Locale Emulator (LEProc.exe) & NTLEA (ntleac.exe) wrapper support
- PNA-proof outbound Long-Poll Relay Bridge to the GalVault NAS Server
"""

from __future__ import annotations

import datetime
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

VERSION = "1.0.0"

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
}

IGNORED_TOP_DIRS = {".accelerate", "_tools"}

TARGET_FOLDER_RE = re.compile(r"^[A-Za-z0-9_.-]+$")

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

INNER_ARCHIVE_EXTS = (".7z", ".rar", ".zip", ".7z.001", ".part1.rar")
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)

CONFIG_LOCK = threading.RLock()
CONFIG: dict[str, Any] = dict(DEFAULT_CONFIG)


def setup_logging() -> logging.Logger:
    logger = logging.getLogger("galvault_agent")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("[%(asctime)s] %(levelname)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    try:
        fh = logging.FileHandler(LOG_PATH, encoding="utf-8")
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


def load_config() -> dict[str, Any]:
    """Load config.json, auto-creating it from config.example.json or defaults if missing."""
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
        _write_config_atomic(CONFIG)
        return dict(CONFIG)


def get_config() -> dict[str, Any]:
    with CONFIG_LOCK:
        return dict(CONFIG)


load_config()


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


# ---------------------------------------------------------------------------
# Smart .exe Discovery & Local Scanner
# ---------------------------------------------------------------------------

def _rank_exe(rel_path: str) -> tuple[int, int, str]:
    """Return sort key (priority_tier, depth_rank, lowercase_rel)."""
    parts = rel_path.split("/")
    filename = parts[-1]
    depth = len(parts) - 1

    # Slightly prefer root or Game/ subfolder over arbitrary deeper subfolders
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
        if lower in IGNORED_TOP_DIRS or lower.startswith("_tmp_") or name.startswith("."):
            continue

        full_path = entry.path
        if _is_collection_folder(name, full_path):
            # Scan children first so we can sum sizes once instead of double-walking disk.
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

    endpoint = f"{target_url}/api/local/sync"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    direct_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with direct_opener.open(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed: Any = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                parsed = {"raw": raw}
            LOG.info("Synced %d local entries to %s (HTTP %s)", count, endpoint, resp.status)
            return {
                "ok": True,
                "synced_count": count,
                "server_url": target_url,
                "local_root": payload["local_root"],
                "status_code": resp.status,
                "server_response": parsed,
            }
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        msg = f"服务端返回错误 HTTP {exc.code}: {err_body or exc.reason}"
        LOG.warning("Sync failed to %s: %s", endpoint, msg)
        return {
            "ok": False,
            "error": msg,
            "scanned_count": count,
            "server_url": target_url,
            "status_code": exc.code,
        }
    except Exception as exc:
        msg = f"无法连接到 GalVault 服务端 ({endpoint}): {exc}"
        LOG.warning("Sync failed: %s", msg)
        return {
            "ok": False,
            "error": msg,
            "scanned_count": count,
            "server_url": target_url,
        }


# ---------------------------------------------------------------------------
# Serial Pull & Extract Worker (Bandizip / 7-Zip / tar.exe)
# ---------------------------------------------------------------------------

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
    """Locate inner .7z / .rar / .zip archive extracted from an outer .tgz."""
    candidates: list[tuple[int, str]] = []
    for root, _dirs, files in os.walk(search_dir):
        for fname in files:
            low = fname.lower()
            if any(low.endswith(ext) for ext in INNER_ARCHIVE_EXTS):
                # Skip secondary multi-part volumes like .part2.rar / .7z.002
                if re.search(r"\.part0*[2-9]\d*\.rar$", low):
                    continue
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
    """Flatten redundant single-directory wrapper layers."""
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


class InstallManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._task_order: list[str] = []
        self._queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self._worker = threading.Thread(target=self._worker_loop, name="GalVaultExtractWorker", daemon=True)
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
        os.makedirs(local_root, exist_ok=True)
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

    def enqueue(self, nas_rel_path: str, target_folder: str, password: str = "") -> dict[str, Any]:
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

        archive_path = safe_resolve_nas(nas_root, nas_rel_path)
        if not os.path.isfile(archive_path):
            raise FileNotFoundError(f"NAS 上未找到归档文件：{archive_path}")

        _resolve_extractor(cfg)

        archive_size = os.path.getsize(archive_path)
        self._check_disk_space(local_root, archive_size)

        with self._lock:
            for tid in self._task_order:
                t = self._tasks.get(tid)
                if t and t["status"] in ("queued", "running") and t["target_folder"].lower() == target_folder.lower():
                    raise FileExistsError(f"目录 {target_folder} 已在安装队列中 (task_id={tid})")

            task_id = uuid.uuid4().hex[:12]
            now = _now_iso()
            task = {
                "task_id": task_id,
                "target_folder": target_folder,
                "nas_rel_path": nas_rel_path.replace("\\", "/"),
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

        self._queue.put((task_id, password or ""))
        LOG.info("Queued install task %s: %s -> %s", task_id, nas_rel_path, target_folder)
        return dict(task)

    def _worker_loop(self) -> None:
        while True:
            task_id, password = self._queue.get()
            try:
                self._execute_task(task_id, password)
            except Exception as exc:
                LOG.exception("Unhandled error in install worker for task %s", task_id)
                self._update_task(
                    task_id,
                    status="error",
                    stage="error",
                    message=f"安装失败：{exc}",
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
    ) -> None:
        kind, bin_path = extractor
        os.makedirs(dest_dir, exist_ok=True)
        if kind == "bz":
            cmd = [bin_path, "x", "-aoa", "-y", f"-o:{dest_dir}"]
            if password:
                cmd.append(f"-p:{password}")
            cmd.append(archive_path)
            tool_label = "Bandizip"
        else:
            cmd = [bin_path, "x", "-aoa", "-y", f"-o{dest_dir}"]
            cmd.append(f"-p{password}" if password else "-p")
            cmd.append(archive_path)
            tool_label = "7-Zip"

        res = _run_silent(cmd)
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "").strip()
            tail = detail[-400:] if detail else f"exit code {res.returncode}"
            hint = "（请检查解压密码是否正确）" if password else ""
            raise RuntimeError(f"{tool_label} 解压失败{hint}：{tail}")

    def _extract_tgz_outer(
        self, archive_path: str, stage_outer: str, extractor: tuple[str, str]
    ) -> str:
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
                    "tar.exe extraction failed (rc=%s), falling back to %s: %s",
                    res.returncode,
                    extractor[0],
                    (res.stderr or res.stdout or "").strip()[:300],
                )
        except OSError as exc:
            LOG.warning("tar.exe unavailable (%s), falling back to %s.", exc, extractor[0])

        if not tar_ok:
            rmtree_force(stage_outer)
            os.makedirs(stage_outer, exist_ok=True)
            self._run_extract(extractor, archive_path, stage_outer, password="")
            # Bandizip/7-Zip may extract .tgz into a single .tar file on first pass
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

    def _execute_task(self, task_id: str, password: str) -> None:
        with self._lock:
            task = dict(self._tasks[task_id])

        cfg = get_config()
        local_root = cfg["local_root"]
        nas_root = cfg["nas_smb_root"]
        target_folder = task["target_folder"]
        nas_rel_path = task["nas_rel_path"]

        dest_dir = safe_resolve_local(local_root, target_folder)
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
            raise FileNotFoundError(f"NAS 上未找到归档文件：{archive_path}")

        extractor = _resolve_extractor(cfg)
        archive_size = os.path.getsize(archive_path)
        self._check_disk_space(local_root, archive_size)

        stage_root = os.path.join(local_root, f"_tmp_galvault_{task_id}")
        stage_outer = os.path.join(stage_root, "outer")
        stage_extract = os.path.join(stage_root, "extract")

        try:
            os.makedirs(stage_root, exist_ok=True)
            low_name = archive_path.lower()
            is_tgz = low_name.endswith(".tgz") or low_name.endswith(".tar.gz")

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
                    # Free disk space immediately once inner archive is extracted
                    rmtree_force(stage_outer)
                else:
                    # .tgz contained game files directly without a second archive layer
                    stage_extract = outer_result_dir
            else:
                tool_name = "Bandizip" if extractor[0] == "bz" else "7-Zip"
                msg = (
                    f"正在使用 {tool_name} 解密并解压游戏归档..."
                    if password
                    else f"正在使用 {tool_name} 解压游戏归档..."
                )
                self._update_task(
                    task_id,
                    stage="extracting",
                    progress=30,
                    message=msg,
                )
                self._run_extract(extractor, archive_path, stage_extract, password=password)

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
            LOG.info("Installed %s to %s", nas_rel_path, dest_dir)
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


INSTALL_MANAGER = InstallManager()


# ---------------------------------------------------------------------------
# Game Launch & Open Directory Actions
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


def launch_local_game(
    local_rel_path: str,
    exe: str | None = None,
    use_le: bool = False,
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

    # Auto-enable Japanese locale wrapper if user requested use_le OR a .le.config marker exists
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
    subprocess.Popen(
        cmd,
        cwd=launch_cwd,
        creationflags=CREATE_NEW_PROCESS_GROUP,
    )
    return {"ok": True, "launched": full_exe_path, "used_le": used_le, "notes": heal_notes}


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
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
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
            if path == "/api/sync":
                req_url = body.get("server_url")
                if isinstance(req_url, str) and req_url.strip():
                    save_config({"server_url": req_url.strip().rstrip("/")})
                result = sync_to_server()
                self._send_json(200 if result.get("ok") else 502, result)

            elif path == "/api/open_dir":
                rel = body.get("local_rel_path", "")
                res = open_local_dir(rel)
                self._send_json(200, res)

            elif path == "/api/launch":
                rel = body.get("local_rel_path")
                if not isinstance(rel, str) or not rel.strip():
                    self._send_json(400, {"ok": False, "error": "缺少 local_rel_path"})
                    return
                res = launch_local_game(
                    local_rel_path=rel,
                    exe=body.get("exe"),
                    use_le=bool(body.get("use_le", False)),
                )
                self._send_json(200, res)

            elif path == "/api/install":
                nas_rel = body.get("nas_rel_path")
                target_folder = body.get("target_folder")
                password = body.get("password") or ""
                if not isinstance(nas_rel, str) or not nas_rel.strip():
                    self._send_json(400, {"ok": False, "error": "缺少 nas_rel_path"})
                    return
                if not isinstance(target_folder, str) or not target_folder.strip():
                    self._send_json(400, {"ok": False, "error": "缺少 target_folder"})
                    return
                task = INSTALL_MANAGER.enqueue(
                    nas_rel_path=nas_rel.strip(),
                    target_folder=target_folder.strip(),
                    password=str(password),
                )
                self._send_json(200, {"ok": True, "task_id": task["task_id"], "task": task})

            else:
                self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {path}"})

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


def _build_ping_dict() -> dict[str, Any]:
    cfg = get_config()
    free_bytes = shutil.disk_usage(cfg["local_root"]).free if os.path.exists(cfg["local_root"]) else 0
    return {
        "ok": True,
        "version": VERSION,
        "local_root": cfg["local_root"],
        "nas_smb_root": cfg["nas_smb_root"],
        "free_gb": bytes_to_gb(free_bytes, 1),
        "server_url": cfg["server_url"],
    }


def _execute_relayed_command(path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    try:
        if path == "/api/sync":
            res = sync_to_server()
            return (200 if res.get("ok") else 502), res
        if path == "/api/open_dir":
            return 200, open_local_dir(body.get("local_rel_path", ""))
        if path == "/api/launch":
            rel = body.get("local_rel_path")
            if not isinstance(rel, str) or not rel.strip():
                return 400, {"ok": False, "error": "缺少 local_rel_path"}
            return 200, launch_local_game(
                local_rel_path=rel,
                exe=body.get("exe"),
                use_le=bool(body.get("use_le", False)),
            )
        if path == "/api/install":
            nas_rel = body.get("nas_rel_path")
            target_folder = body.get("target_folder")
            password = body.get("password") or ""
            if not isinstance(nas_rel, str) or not nas_rel.strip():
                return 400, {"ok": False, "error": "缺少 nas_rel_path"}
            if not isinstance(target_folder, str) or not target_folder.strip():
                return 400, {"ok": False, "error": "缺少 target_folder"}
            task = INSTALL_MANAGER.enqueue(
                nas_rel_path=nas_rel.strip(),
                target_folder=target_folder.strip(),
                password=str(password),
            )
            return 200, {"ok": True, "task_id": task["task_id"], "task": task}
        return 404, {"ok": False, "error": f"Unknown relayed command: {path}"}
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
        has_running = any(t.get("status") == "running" for t in tasks)
        wait_s = 1.0 if has_running else 10.0

        payload = {
            "ping": _build_ping_dict(),
            "tasks": tasks,
            "wait_s": wait_s,
        }
        try:
            req = urllib.request.Request(
                f"{srv}/api/agent_bridge/poll",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json; charset=utf-8"},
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
                        headers={"Content-Type": "application/json; charset=utf-8"},
                        method="POST",
                    )
                    opener.open(r_req, timeout=10.0).read()
        except Exception:
            time.sleep(3.0)


def run_server() -> None:
    cfg = load_config()
    host = cfg["host"]
    port = int(cfg["port"])

    server = ThreadingHTTPServer((host, port), GalVaultHandler)
    LOG.info("GalVault Local Agent v%s listening on http://%s:%d", VERSION, host, port)
    LOG.info("Local root: %s | NAS root: %s | Server: %s", cfg["local_root"], cfg["nas_smb_root"], cfg["server_url"])

    threading.Thread(target=_relay_bridge_loop, name="GalVaultRelayBridge", daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOG.info("GalVault Local Agent shutting down...")
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
