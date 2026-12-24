"""
GalVault SQLite database layer (100% Python stdlib).

Designed to work reliably on both local ZFS (TrueNAS Docker) and SMB shares
(Windows testing) using PRAGMA journal_mode=DELETE, synchronous=NORMAL, and
a process-wide threading.RLock around database operations.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

GAL_ROOT = os.environ.get("GAL_ROOT", "/data/library")
APP_DATA_DIR = os.environ.get(
    "GAL_APP_DATA", os.path.join(GAL_ROOT, "00_Manager", "app_data")
)
COVERS_DIR = os.environ.get(
    "GAL_COVERS_DIR", os.path.join(GAL_ROOT, "00_Manager", "covers")
)
DB_PATH = os.path.join(APP_DATA_DIR, "galvault.db")

_DB_LOCK = threading.RLock()
_CONN: Optional[sqlite3.Connection] = None
_ACTIVE_DB_PATH: Optional[str] = None

ITEM_COLUMNS = (
    "id",
    "romaji_key",
    "title_cn",
    "title_jp",
    "title_en",
    "item_type",
    "location",
    "local_rel_path",
    "local_exes",
    "local_size_gb",
    "nas_rel_path",
    "nas_size_gb",
    "parent_pack",
    "inner_archive_name",
    "password",
    "developer",
    "released",
    "rating",
    "votecount",
    "description",
    "tags",
    "cover_url",
    "vndb_id",
    "bgm_id",
    "is_nsfw_cover",
    "play_status",
    "favorite",
    "notes",
)

EDITABLE_FIELDS = {
    "romaji_key",
    "title_cn",
    "title_jp",
    "title_en",
    "item_type",
    "parent_pack",
    "password",
    "developer",
    "released",
    "rating",
    "votecount",
    "description",
    "tags",
    "cover_url",
    "vndb_id",
    "bgm_id",
    "is_nsfw_cover",
    "play_status",
    "favorite",
    "notes",
}

_NORM_SUFFIX_RE = re.compile(
    r"(?:_Main_with_Extras_PW\w+|_PW\w+|_Main|_v\d+(?:\.\d+)*|_V\d+(?:\.\d+)*|_ISO|_Ed\d+|_Collection)$",
    re.IGNORECASE,
)


def normalize_romaji_key(name: str) -> str:
    """Normalize a romaji/folder/archive key for cross-matching Local and NAS items."""
    if not name:
        return ""
    s = name.strip()
    # Strip common archive extensions
    s = re.sub(r"\.(?:zip|rar|7z|tgz|tar|gz|iso)$", "", s, flags=re.IGNORECASE)
    # Iteratively strip matching edition/location suffixes
    for _ in range(4):
        new_s = _NORM_SUFFIX_RE.sub("", s)
        if new_s == s:
            break
        s = new_s
    s = re.sub(r"[\s\-]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s.lower()


def _ensure_dirs(db_path: str) -> None:
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    os.makedirs(COVERS_DIR, exist_ok=True)


def init_db(db_path: Optional[str] = None) -> str:
    """Initialize SQLite database, tables, and indexes."""
    global _CONN, _ACTIVE_DB_PATH, DB_PATH
    target_path = db_path or DB_PATH
    with _DB_LOCK:
        _ensure_dirs(target_path)
        if _CONN is not None and _ACTIVE_DB_PATH != target_path:
            try:
                _CONN.close()
            except Exception:
                pass
            _CONN = None
        DB_PATH = target_path
        _ACTIVE_DB_PATH = target_path
        conn = _get_conn()
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                romaji_key TEXT NOT NULL DEFAULT '',
                title_cn TEXT NOT NULL DEFAULT '',
                title_jp TEXT NOT NULL DEFAULT '',
                title_en TEXT NOT NULL DEFAULT '',
                item_type TEXT NOT NULL DEFAULT 'single',
                location TEXT NOT NULL DEFAULT 'nas',
                local_rel_path TEXT NOT NULL DEFAULT '',
                local_exes TEXT NOT NULL DEFAULT '[]',
                local_size_gb REAL NOT NULL DEFAULT 0.0,
                nas_rel_path TEXT NOT NULL DEFAULT '',
                nas_size_gb REAL NOT NULL DEFAULT 0.0,
                parent_pack TEXT NOT NULL DEFAULT '',
                inner_archive_name TEXT NOT NULL DEFAULT '',
                password TEXT NOT NULL DEFAULT '',
                developer TEXT NOT NULL DEFAULT '',
                released TEXT NOT NULL DEFAULT '',
                rating REAL NOT NULL DEFAULT 0.0,
                votecount INTEGER NOT NULL DEFAULT 0,
                description TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '[]',
                cover_url TEXT NOT NULL DEFAULT '',
                vndb_id TEXT NOT NULL DEFAULT '',
                bgm_id TEXT NOT NULL DEFAULT '',
                is_nsfw_cover INTEGER NOT NULL DEFAULT 1,
                play_status TEXT NOT NULL DEFAULT 'unplayed',
                favorite INTEGER NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL DEFAULT 0.0
            );

            CREATE INDEX IF NOT EXISTS idx_items_nas_rel_path ON items(nas_rel_path);
            CREATE INDEX IF NOT EXISTS idx_items_local_rel_path ON items(local_rel_path);
            CREATE INDEX IF NOT EXISTS idx_items_romaji_key ON items(romaji_key);
            CREATE INDEX IF NOT EXISTS idx_items_item_type ON items(item_type);
            CREATE INDEX IF NOT EXISTS idx_items_location ON items(location);
            CREATE INDEX IF NOT EXISTS idx_items_parent_pack ON items(parent_pack);

            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT ''
            );
            """
        )
        conn.commit()
    return target_path


def _get_conn() -> sqlite3.Connection:
    global _CONN, _ACTIVE_DB_PATH
    if _CONN is None:
        target = _ACTIVE_DB_PATH or DB_PATH
        _ensure_dirs(target)
        conn = sqlite3.connect(target, timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=DELETE;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=30000;")
        _CONN = conn
        _ACTIVE_DB_PATH = target
    return _CONN


def close_db() -> None:
    global _CONN
    with _DB_LOCK:
        if _CONN is not None:
            try:
                _CONN.close()
            except Exception:
                pass
            _CONN = None


def _parse_json_list(raw: Any) -> List[str]:
    if isinstance(raw, list):
        return [str(x) for x in raw if str(x).strip()]
    if not raw:
        return []
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                return [str(x) for x in data if str(x).strip()]
        except Exception:
            return [p.strip() for p in raw.split(",") if p.strip()]
    return []


def row_to_item(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "romaji_key": row["romaji_key"] or "",
        "title_cn": row["title_cn"] or "",
        "title_jp": row["title_jp"] or "",
        "title_en": row["title_en"] or "",
        "item_type": row["item_type"] or "single",
        "location": row["location"] or "nas",
        "local_rel_path": row["local_rel_path"] or "",
        "local_exes": _parse_json_list(row["local_exes"]),
        "local_size_gb": round(float(row["local_size_gb"] or 0.0), 2),
        "nas_rel_path": row["nas_rel_path"] or "",
        "nas_size_gb": round(float(row["nas_size_gb"] or 0.0), 2),
        "parent_pack": row["parent_pack"] or "",
        "inner_archive_name": row["inner_archive_name"] or "",
        "password": row["password"] or "",
        "developer": row["developer"] or "",
        "released": row["released"] or "",
        "rating": round(float(row["rating"] or 0.0), 2),
        "votecount": int(row["votecount"] or 0),
        "description": row["description"] or "",
        "tags": _parse_json_list(row["tags"]),
        "cover_url": row["cover_url"] or "",
        "vndb_id": row["vndb_id"] or "",
        "bgm_id": row["bgm_id"] or "",
        "is_nsfw_cover": int(row["is_nsfw_cover"] if row["is_nsfw_cover"] is not None else 1),
        "play_status": row["play_status"] or "unplayed",
        "favorite": int(row["favorite"] or 0),
        "notes": row["notes"] or "",
    }


def set_meta(key: str, value: str) -> None:
    with _DB_LOCK:
        conn = _get_conn()
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        conn.commit()


def get_meta(key: str, default: str = "") -> str:
    with _DB_LOCK:
        conn = _get_conn()
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def count_items() -> int:
    with _DB_LOCK:
        conn = _get_conn()
        row = conn.execute("SELECT COUNT(*) AS c FROM items").fetchone()
        return int(row["c"]) if row else 0


def get_item(item_id: int) -> Optional[Dict[str, Any]]:
    with _DB_LOCK:
        conn = _get_conn()
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return row_to_item(row) if row else None


def get_all_items() -> List[Dict[str, Any]]:
    with _DB_LOCK:
        conn = _get_conn()
        rows = conn.execute("SELECT * FROM items ORDER BY id ASC").fetchall()
        return [row_to_item(r) for r in rows]


def get_stats() -> Dict[str, Any]:
    with _DB_LOCK:
        conn = _get_conn()
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN location IN ('local', 'both') THEN 1 ELSE 0 END) AS local_count,
                SUM(CASE WHEN location IN ('nas', 'both') THEN 1 ELSE 0 END) AS nas_count,
                SUM(CASE WHEN item_type = 'tgz_subitem' THEN 1 ELSE 0 END) AS tgz_count,
                SUM(CASE WHEN (cover_url != '' OR vndb_id != '' OR bgm_id != '') THEN 1 ELSE 0 END) AS scraped_count,
                SUM(CASE WHEN location IN ('local', 'both') AND parent_pack = '' THEN local_size_gb ELSE 0.0 END) AS local_total_gb,
                SUM(CASE WHEN location IN ('nas', 'both') AND item_type != 'tgz_subitem' THEN nas_size_gb ELSE 0.0 END) AS nas_total_gb
            FROM items
            """
        ).fetchone()
        if not row:
            return {
                "total": 0,
                "local_count": 0,
                "nas_count": 0,
                "tgz_count": 0,
                "scraped_count": 0,
                "local_total_gb": 0.0,
                "nas_total_gb": 0.0,
            }
        return {
            "total": int(row["total"] or 0),
            "local_count": int(row["local_count"] or 0),
            "nas_count": int(row["nas_count"] or 0),
            "tgz_count": int(row["tgz_count"] or 0),
            "scraped_count": int(row["scraped_count"] or 0),
            "local_total_gb": round(float(row["local_total_gb"] or 0.0), 2),
            "nas_total_gb": round(float(row["nas_total_gb"] or 0.0), 2),
        }


def query_items(params: Dict[str, str]) -> Tuple[List[Dict[str, Any]], int]:
    """Query items with search, filtering, and sorting."""
    where: List[str] = []
    args: List[Any] = []

    q = (params.get("q") or "").strip()
    if q:
        # Support multi-term space-separated search
        terms = [t for t in q.split() if t]
        for term in terms:
            like = f"%{term}%"
            where.append(
                "("
                "romaji_key LIKE ? OR title_cn LIKE ? OR title_jp LIKE ? OR title_en LIKE ? "
                "OR developer LIKE ? OR inner_archive_name LIKE ? OR parent_pack LIKE ? "
                "OR nas_rel_path LIKE ? OR local_rel_path LIKE ? OR notes LIKE ? OR tags LIKE ?"
                ")"
            )
            args.extend([like] * 11)

    location = (params.get("location") or "").strip().lower()
    if location and location != "all":
        if location == "local":
            where.append("location IN ('local', 'both')")
        elif location == "nas":
            where.append("location IN ('nas', 'both')")
        elif location == "both":
            where.append("location = 'both'")
        elif location == "local_only":
            where.append("location = 'local'")
        elif location == "nas_only":
            where.append("location = 'nas'")

    item_type = (params.get("item_type") or "").strip().lower()
    if item_type and item_type != "all":
        types = [t.strip() for t in item_type.split(",") if t.strip()]
        if len(types) == 1:
            where.append("item_type = ?")
            args.append(types[0])
        elif types:
            placeholders = ",".join("?" for _ in types)
            where.append(f"item_type IN ({placeholders})")
            args.extend(types)

    play_status = (params.get("play_status") or "").strip().lower()
    if play_status and play_status != "all":
        where.append("play_status = ?")
        args.append(play_status)

    favorite = (params.get("favorite") or "").strip().lower()
    if favorite in ("1", "true", "yes"):
        where.append("favorite = 1")

    scraped = (params.get("scraped") or "").strip().lower()
    if scraped in ("1", "true", "yes"):
        where.append("(cover_url != '' OR vndb_id != '' OR bgm_id != '')")
    elif scraped in ("0", "false", "no"):
        where.append("(cover_url = '' AND vndb_id = '' AND bgm_id = '')")

    parent_pack = (params.get("parent_pack") or "").strip()
    if parent_pack and parent_pack != "all":
        where.append("parent_pack = ?")
        args.append(parent_pack)

    sort_key = (params.get("sort") or "").strip().lower()
    title_expr = "LOWER(COALESCE(NULLIF(title_cn, ''), NULLIF(title_jp, ''), romaji_key))"
    sort_map = {
        "title": f"{title_expr} ASC, id ASC",
        "title_asc": f"{title_expr} ASC, id ASC",
        "name": f"{title_expr} ASC, id ASC",
        "title_desc": f"{title_expr} DESC, id ASC",
        "rating": "rating DESC, votecount DESC, id ASC",
        "rating_desc": "rating DESC, votecount DESC, id ASC",
        "rating_asc": "rating ASC, id ASC",
        "released": "released DESC, id ASC",
        "released_desc": "released DESC, id ASC",
        "released_asc": "CASE WHEN released = '' THEN 1 ELSE 0 END ASC, released ASC, id ASC",
        "size": "MAX(local_size_gb, nas_size_gb) DESC, id ASC",
        "size_desc": "MAX(local_size_gb, nas_size_gb) DESC, id ASC",
        "size_asc": "MAX(local_size_gb, nas_size_gb) ASC, id ASC",
        "favorite": f"favorite DESC, rating DESC, {title_expr} ASC",
        "id": "id ASC",
        "id_asc": "id ASC",
        "id_desc": "id DESC",
        "newest": "id DESC",
    }
    order_by = sort_map.get(
        sort_key,
        f"favorite DESC, CASE WHEN item_type = 'tgz_subitem' THEN 1 ELSE 0 END ASC, "
        f"CASE WHEN location IN ('local', 'both') THEN 0 ELSE 1 END ASC, {title_expr} ASC",
    )

    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    sql = f"SELECT * FROM items {where_sql} ORDER BY {order_by}"

    with _DB_LOCK:
        conn = _get_conn()
        rows = conn.execute(sql, args).fetchall()
        items = [row_to_item(r) for r in rows]
        return items, len(items)


def update_item(
    item_id: int, fields: Dict[str, Any], allow_all: bool = False
) -> Optional[Dict[str, Any]]:
    """Update specified fields of an item and return the updated Item dict."""
    if not fields:
        return get_item(item_id)

    allowed = set(ITEM_COLUMNS) - {"id"} if allow_all else EDITABLE_FIELDS
    updates: List[str] = []
    values: List[Any] = []

    for key, val in fields.items():
        if key not in allowed:
            continue
        if key in ("tags", "local_exes"):
            val = json.dumps(_parse_json_list(val), ensure_ascii=False)
        elif key in ("rating", "local_size_gb", "nas_size_gb"):
            try:
                val = round(float(val or 0.0), 2)
            except (TypeError, ValueError):
                val = 0.0
        elif key in ("votecount", "favorite", "is_nsfw_cover"):
            if isinstance(val, bool):
                val = 1 if val else 0
            else:
                try:
                    val = int(val or 0)
                except (TypeError, ValueError):
                    val = 0
        else:
            val = "" if val is None else str(val)
        updates.append(f"{key} = ?")
        values.append(val)

    if not updates:
        return get_item(item_id)

    updates.append("updated_at = ?")
    values.append(time.time())
    values.append(item_id)

    with _DB_LOCK:
        conn = _get_conn()
        cur = conn.execute(
            f"UPDATE items SET {', '.join(updates)} WHERE id = ?", values
        )
        conn.commit()
        if cur.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return row_to_item(row) if row else None


def upsert_nas_items(nas_entries: List[Dict[str, Any]], prune_missing: bool = True) -> int:
    """
    Upsert NAS-scanned items while preserving user edits and scraped metadata.
    Matches existing rows primarily by nas_rel_path, or secondarily merges into
    an existing local-only item whose normalized romaji_key matches.
    """
    now = time.time()
    seen_nas_paths = set()
    upserted = 0

    with _DB_LOCK:
        conn = _get_conn()
        existing_rows = conn.execute("SELECT * FROM items").fetchall()
        by_nas_path: Dict[str, sqlite3.Row] = {}
        local_only_by_norm: Dict[str, List[sqlite3.Row]] = {}

        for r in existing_rows:
            np = r["nas_rel_path"] or ""
            if np:
                by_nas_path[np] = r
            elif r["local_rel_path"]:
                nk = normalize_romaji_key(r["romaji_key"])
                if nk:
                    local_only_by_norm.setdefault(nk, []).append(r)

        for entry in nas_entries:
            nas_rel_path = (entry.get("nas_rel_path") or "").replace("\\", "/").strip("/")
            if not nas_rel_path:
                continue
            seen_nas_paths.add(nas_rel_path)

            romaji_key = entry.get("romaji_key") or ""
            item_type = entry.get("item_type") or "single"
            nas_size_gb = round(float(entry.get("nas_size_gb") or 0.0), 2)
            parent_pack = entry.get("parent_pack") or ""
            inner_archive_name = entry.get("inner_archive_name") or ""
            title_cn = entry.get("title_cn") or ""
            title_jp = entry.get("title_jp") or ""
            title_en = entry.get("title_en") or ""
            password = entry.get("password") or ""
            developer = entry.get("developer") or ""
            released = entry.get("released") or ""
            notes = entry.get("notes") or ""

            row = by_nas_path.get(nas_rel_path)
            if row is None and item_type != "tgz_subitem":
                nk = normalize_romaji_key(romaji_key)
                candidates = local_only_by_norm.get(nk, [])
                if candidates:
                    row = candidates.pop(0)
                    by_nas_path[nas_rel_path] = row

            if row is not None:
                has_local = bool(row["local_rel_path"])
                new_loc = "both" if has_local else "nas"
                # Preserve existing non-empty user/scraped metadata
                conn.execute(
                    """
                    UPDATE items SET
                        romaji_key = CASE WHEN romaji_key = '' THEN ? ELSE romaji_key END,
                        title_cn = CASE WHEN title_cn = '' THEN ? ELSE title_cn END,
                        title_jp = CASE WHEN title_jp = '' THEN ? ELSE title_jp END,
                        title_en = CASE WHEN title_en = '' THEN ? ELSE title_en END,
                        item_type = ?,
                        location = ?,
                        nas_rel_path = ?,
                        nas_size_gb = ?,
                        parent_pack = CASE WHEN ? != '' THEN ? ELSE parent_pack END,
                        inner_archive_name = CASE WHEN ? != '' THEN ? ELSE inner_archive_name END,
                        password = CASE WHEN password = '' THEN ? ELSE password END,
                        developer = CASE WHEN developer = '' THEN ? ELSE developer END,
                        released = CASE WHEN released = '' THEN ? ELSE released END,
                        notes = CASE WHEN notes = '' THEN ? ELSE notes END,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        romaji_key,
                        title_cn,
                        title_jp,
                        title_en,
                        item_type,
                        new_loc,
                        nas_rel_path,
                        nas_size_gb,
                        parent_pack,
                        parent_pack,
                        inner_archive_name,
                        inner_archive_name,
                        password,
                        developer,
                        released,
                        notes,
                        now,
                        row["id"],
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO items (
                        romaji_key, title_cn, title_jp, title_en,
                        item_type, location, local_rel_path, local_exes, local_size_gb,
                        nas_rel_path, nas_size_gb, parent_pack, inner_archive_name,
                        password, developer, released, notes, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'nas', '', '[]', 0.0, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        romaji_key,
                        title_cn,
                        title_jp,
                        title_en,
                        item_type,
                        nas_rel_path,
                        nas_size_gb,
                        parent_pack,
                        inner_archive_name,
                        password,
                        developer,
                        released,
                        notes,
                        now,
                    ),
                )
            upserted += 1

        if prune_missing and seen_nas_paths:
            for np, row in by_nas_path.items():
                if np not in seen_nas_paths:
                    if row["local_rel_path"]:
                        conn.execute(
                            """
                            UPDATE items SET
                                location = 'local',
                                nas_rel_path = '',
                                nas_size_gb = 0.0,
                                updated_at = ?
                            WHERE id = ?
                            """,
                            (now, row["id"]),
                        )
                    else:
                        conn.execute("DELETE FROM items WHERE id = ?", (row["id"],))

        conn.commit()
    return upserted


def upsert_local_items(local_entries: List[Dict[str, Any]], local_root: str = "") -> int:
    """
    Reconcile local PC inventory with the SQLite database.
    Links local items to existing NAS items when normalized romaji_key matches,
    clears stale local paths, and preserves all user/scraped metadata.
    """
    now = time.time()
    seen_local_paths = set()
    claimed_row_ids = set()
    synced = 0

    with _DB_LOCK:
        conn = _get_conn()
        existing_rows = conn.execute("SELECT * FROM items").fetchall()

        by_local_path: Dict[str, sqlite3.Row] = {}
        nas_by_norm: Dict[str, List[sqlite3.Row]] = {}
        for r in existing_rows:
            lp = (r["local_rel_path"] or "").replace("\\", "/").strip("/")
            if lp:
                by_local_path[lp] = r
            if r["nas_rel_path"]:
                nk = normalize_romaji_key(r["romaji_key"])
                if nk:
                    nas_by_norm.setdefault(nk, []).append(r)

        # Sort candidate NAS lists so non-tgz_subitem matches take priority
        for nk, rows in nas_by_norm.items():
            rows.sort(key=lambda r: (1 if r["item_type"] == "tgz_subitem" else 0, r["id"]))

        for entry in local_entries:
            local_rel_path = (entry.get("local_rel_path") or "").replace("\\", "/").strip("/")
            if not local_rel_path:
                continue
            seen_local_paths.add(local_rel_path)

            romaji_key = entry.get("romaji_key") or os.path.basename(local_rel_path)
            parent_pack = entry.get("parent_pack") or ""
            local_exes = json.dumps(_parse_json_list(entry.get("local_exes")), ensure_ascii=False)
            local_size_gb = round(float(entry.get("local_size_gb") or 0.0), 2)
            item_type = entry.get("item_type") or "single"
            title_cn = entry.get("title_cn") or ""
            title_jp = entry.get("title_jp") or ""
            title_en = entry.get("title_en") or ""
            password = entry.get("password") or ""
            developer = entry.get("developer") or ""
            notes = entry.get("notes") or ""

            row = by_local_path.get(local_rel_path)
            if row is None:
                nk = normalize_romaji_key(romaji_key)
                for cand in nas_by_norm.get(nk, []):
                    if cand["id"] in claimed_row_ids:
                        continue
                    # Do not auto-merge a local unpacked folder into a tgz_subitem inside a mega pack
                    if cand["item_type"] == "tgz_subitem":
                        continue
                    # Do not hijack a NAS row that is still linked to another active local_rel_path
                    cand_lp = (cand["local_rel_path"] or "").replace("\\", "/").strip("/")
                    if cand_lp and cand_lp != local_rel_path and cand_lp in seen_local_paths:
                        continue
                    row = cand
                    break

            if row is not None:
                claimed_row_ids.add(row["id"])
                has_nas = bool(row["nas_rel_path"])
                new_loc = "both" if has_nas else "local"
                conn.execute(
                    """
                    UPDATE items SET
                        romaji_key = CASE WHEN romaji_key = '' THEN ? ELSE romaji_key END,
                        title_cn = CASE WHEN title_cn = '' THEN ? ELSE title_cn END,
                        title_jp = CASE WHEN title_jp = '' THEN ? ELSE title_jp END,
                        title_en = CASE WHEN title_en = '' THEN ? ELSE title_en END,
                        item_type = CASE WHEN item_type = '' THEN ? ELSE item_type END,
                        location = ?,
                        local_rel_path = ?,
                        local_exes = ?,
                        local_size_gb = ?,
                        parent_pack = CASE WHEN parent_pack = '' THEN ? ELSE parent_pack END,
                        password = CASE WHEN password = '' THEN ? ELSE password END,
                        developer = CASE WHEN developer = '' THEN ? ELSE developer END,
                        notes = CASE WHEN notes = '' THEN ? ELSE notes END,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        romaji_key,
                        title_cn,
                        title_jp,
                        title_en,
                        item_type,
                        new_loc,
                        local_rel_path,
                        local_exes,
                        local_size_gb,
                        parent_pack,
                        password,
                        developer,
                        notes,
                        now,
                        row["id"],
                    ),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO items (
                        romaji_key, title_cn, title_jp, title_en,
                        item_type, location, local_rel_path, local_exes, local_size_gb,
                        nas_rel_path, nas_size_gb, parent_pack,
                        password, developer, notes, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'local', ?, ?, ?, '', 0.0, ?, ?, ?, ?, ?)
                    """,
                    (
                        romaji_key,
                        title_cn,
                        title_jp,
                        title_en,
                        item_type,
                        local_rel_path,
                        local_exes,
                        local_size_gb,
                        parent_pack,
                        password,
                        developer,
                        notes,
                        now,
                    ),
                )
                claimed_row_ids.add(cur.lastrowid)
            synced += 1

        # Clear or remove previously-local rows no longer present on local PC
        for lp, row in by_local_path.items():
            if lp not in seen_local_paths and row["id"] not in claimed_row_ids:
                if row["nas_rel_path"]:
                    conn.execute(
                        """
                        UPDATE items SET
                            location = 'nas',
                            local_rel_path = '',
                            local_exes = '[]',
                            local_size_gb = 0.0,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (now, row["id"]),
                    )
                else:
                    conn.execute("DELETE FROM items WHERE id = ?", (row["id"],))

        if local_root:
            conn.execute(
                "INSERT INTO meta (key, value) VALUES ('local_root', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (local_root,),
            )
        conn.execute(
            "INSERT INTO meta (key, value) VALUES ('last_local_sync_at', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(int(now)),),
        )
        conn.commit()
    return synced
