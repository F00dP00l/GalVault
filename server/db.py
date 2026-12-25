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
SAVES_DIR = os.environ.get(
    "GAL_SAVES_DIR", os.path.join(GAL_ROOT, "00_Manager", "saves")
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
    "play_time_minutes",
    "last_played_at",
    "save_backup_at",
    "save_backup_count",
    "archive_subitems",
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
    "play_time_minutes",
    "last_played_at",
    "archive_subitems",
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
    os.makedirs(SAVES_DIR, exist_ok=True)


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
                play_time_minutes INTEGER NOT NULL DEFAULT 0,
                last_played_at REAL NOT NULL DEFAULT 0.0,
                save_backup_at REAL NOT NULL DEFAULT 0.0,
                save_backup_count INTEGER NOT NULL DEFAULT 0,
                archive_subitems TEXT NOT NULL DEFAULT '[]',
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
        # Idempotent schema migration for pre-v1.2 databases
        existing_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(items)").fetchall()
        }
        migrations = [
            ("play_time_minutes", "INTEGER NOT NULL DEFAULT 0"),
            ("last_played_at", "REAL NOT NULL DEFAULT 0.0"),
            ("save_backup_at", "REAL NOT NULL DEFAULT 0.0"),
            ("save_backup_count", "INTEGER NOT NULL DEFAULT 0"),
            ("archive_subitems", "TEXT NOT NULL DEFAULT '[]'"),
        ]
        for col_name, col_def in migrations:
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE items ADD COLUMN {col_name} {col_def}")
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


def _parse_json_objects(raw: Any) -> List[Dict[str, Any]]:
    if isinstance(raw, list):
        return [dict(x) for x in raw if isinstance(x, dict)]
    if not raw:
        return []
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                return [dict(x) for x in data if isinstance(x, dict)]
        except Exception:
            return []
    return []


def row_to_item(row: sqlite3.Row) -> Dict[str, Any]:
    keys = row.keys()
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
        "play_time_minutes": int(row["play_time_minutes"] or 0) if "play_time_minutes" in keys else 0,
        "last_played_at": float(row["last_played_at"] or 0.0) if "last_played_at" in keys else 0.0,
        "save_backup_at": float(row["save_backup_at"] or 0.0) if "save_backup_at" in keys else 0.0,
        "save_backup_count": int(row["save_backup_count"] or 0) if "save_backup_count" in keys else 0,
        "archive_subitems": _parse_json_objects(row["archive_subitems"]) if "archive_subitems" in keys else [],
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
                SUM(CASE WHEN location = 'both' THEN 1 ELSE 0 END) AS both_count,
                SUM(CASE WHEN item_type = 'tgz_subitem' THEN 1 ELSE 0 END) AS tgz_count,
                SUM(CASE WHEN (cover_url != '' OR vndb_id != '' OR bgm_id != '') THEN 1 ELSE 0 END) AS scraped_count,
                SUM(CASE WHEN location IN ('local', 'both') AND parent_pack = '' THEN local_size_gb ELSE 0.0 END) AS local_total_gb,
                SUM(CASE WHEN location IN ('nas', 'both') AND item_type != 'tgz_subitem' THEN nas_size_gb ELSE 0.0 END) AS nas_total_gb,
                SUM(play_time_minutes) AS total_play_minutes,
                SUM(CASE WHEN save_backup_count > 0 THEN 1 ELSE 0 END) AS saved_games_count
            FROM items
            """
        ).fetchone()
        if not row:
            return {
                "total": 0,
                "local_count": 0,
                "nas_count": 0,
                "both_count": 0,
                "tgz_count": 0,
                "scraped_count": 0,
                "local_total_gb": 0.0,
                "nas_total_gb": 0.0,
                "total_play_minutes": 0,
                "saved_games_count": 0,
            }
        return {
            "total": int(row["total"] or 0),
            "local_count": int(row["local_count"] or 0),
            "nas_count": int(row["nas_count"] or 0),
            "both_count": int(row["both_count"] or 0),
            "tgz_count": int(row["tgz_count"] or 0),
            "scraped_count": int(row["scraped_count"] or 0),
            "local_total_gb": round(float(row["local_total_gb"] or 0.0), 2),
            "nas_total_gb": round(float(row["nas_total_gb"] or 0.0), 2),
            "total_play_minutes": int(row["total_play_minutes"] or 0),
            "saved_games_count": int(row["saved_games_count"] or 0),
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
        "playtime": "play_time_minutes DESC, last_played_at DESC, id ASC",
        "play_time_desc": "play_time_minutes DESC, last_played_at DESC, id ASC",
        "last_played": "last_played_at DESC, id ASC",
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
        elif key == "archive_subitems":
            val = json.dumps(_parse_json_objects(val), ensure_ascii=False)
        elif key in ("rating", "local_size_gb", "nas_size_gb"):
            try:
                val = round(float(val or 0.0), 2)
            except (TypeError, ValueError):
                val = 0.0
        elif key in ("last_played_at", "save_backup_at"):
            try:
                val = float(val or 0.0)
            except (TypeError, ValueError):
                val = 0.0
        elif key in ("play_time_minutes", "save_backup_count"):
            try:
                val = max(0, int(val or 0))
            except (TypeError, ValueError):
                val = 0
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


def _find_item_row(
    conn: sqlite3.Connection,
    item_id: Any = None,
    local_rel_path: str = "",
    romaji_key: str = "",
    nas_rel_path: str = "",
) -> Optional[sqlite3.Row]:
    """Locate an existing item row by item_id, normalized local_rel_path, romaji_key, or nas_rel_path."""
    if item_id is not None and str(item_id).strip() != "":
        try:
            iid = int(item_id)
            if iid > 0:
                row = conn.execute("SELECT * FROM items WHERE id = ?", (iid,)).fetchone()
                if row is not None:
                    return row
        except (TypeError, ValueError):
            pass

    norm_local = (local_rel_path or "").replace("\\", "/").strip("/")
    if norm_local:
        row = conn.execute(
            "SELECT * FROM items WHERE local_rel_path = ? ORDER BY id ASC LIMIT 1",
            (norm_local,),
        ).fetchone()
        if row is not None:
            return row
        norm_local_l = norm_local.lower()
        for r in conn.execute("SELECT * FROM items WHERE local_rel_path != ''").fetchall():
            if (r["local_rel_path"] or "").replace("\\", "/").strip("/").lower() == norm_local_l:
                return r

    nk = normalize_romaji_key(romaji_key or "")
    if nk:
        matches: List[sqlite3.Row] = []
        for r in conn.execute("SELECT * FROM items").fetchall():
            if normalize_romaji_key(r["romaji_key"] or "") == nk:
                matches.append(r)
        if matches:
            matches.sort(
                key=lambda r: (
                    1 if r["item_type"] == "tgz_subitem" else 0,
                    0 if r["location"] in ("local", "both") else 1,
                    r["id"],
                )
            )
            return matches[0]

    norm_nas = (nas_rel_path or "").replace("\\", "/").strip("/")
    if norm_nas:
        row = conn.execute(
            "SELECT * FROM items WHERE nas_rel_path = ? ORDER BY id ASC LIMIT 1",
            (norm_nas,),
        ).fetchone()
        if row is not None:
            return row

    return None


def complete_archive_to_nas(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Record completion of a Local -> NAS cold archive operation while preserving
    100% of scraped metadata, playtime, save backups, notes, and favorites.
    """
    item_id = payload.get("item_id")
    local_rel_path = (str(payload.get("local_rel_path") or "")).replace("\\", "/").strip("/")
    romaji_key = str(payload.get("romaji_key") or "").strip()
    nas_rel_path = (str(payload.get("nas_rel_path") or "")).replace("\\", "/").strip("/")
    try:
        nas_size_gb = round(float(payload.get("nas_size_gb") or 0.0), 2)
    except (TypeError, ValueError):
        nas_size_gb = 0.0
    deleted_local = bool(payload.get("deleted_local", False))
    item_type = str(payload.get("item_type") or "").strip().lower()
    parent_pack = str(payload.get("parent_pack") or "").strip()
    now = time.time()

    with _DB_LOCK:
        conn = _get_conn()
        row = _find_item_row(
            conn,
            item_id=item_id,
            local_rel_path=local_rel_path,
            romaji_key=romaji_key,
            nas_rel_path=nas_rel_path,
        )
        if row is None:
            if not nas_rel_path:
                return None
            # Insert a minimal record if archiving a brand-new folder not yet in DB
            inferred_key = romaji_key or os.path.splitext(os.path.basename(nas_rel_path))[0]
            inferred_type = item_type or ("series" if parent_pack else "single")
            loc = "nas" if deleted_local else ("both" if local_rel_path else "nas")
            cur = conn.execute(
                """
                INSERT INTO items (
                    romaji_key, item_type, location, local_rel_path, local_exes,
                    local_size_gb, nas_rel_path, nas_size_gb, parent_pack, updated_at
                ) VALUES (?, ?, ?, ?, '[]', 0.0, ?, ?, ?, ?)
                """,
                (
                    inferred_key,
                    inferred_type,
                    loc,
                    "" if deleted_local else local_rel_path,
                    nas_rel_path,
                    nas_size_gb,
                    parent_pack,
                    now,
                ),
            )
            conn.commit()
            new_row = conn.execute("SELECT * FROM items WHERE id = ?", (cur.lastrowid,)).fetchone()
            return row_to_item(new_row) if new_row else None

        new_parent_pack = row["parent_pack"] or parent_pack
        new_item_type = row["item_type"] or item_type or "single"
        if deleted_local:
            conn.execute(
                """
                UPDATE items SET
                    nas_rel_path = ?,
                    nas_size_gb = ?,
                    location = 'nas',
                    local_rel_path = '',
                    local_exes = '[]',
                    local_size_gb = 0.0,
                    parent_pack = ?,
                    item_type = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (nas_rel_path, nas_size_gb, new_parent_pack, new_item_type, now, row["id"]),
            )
        else:
            new_loc = "both" if (row["local_rel_path"] or local_rel_path) else "nas"
            kept_local = row["local_rel_path"] or local_rel_path
            conn.execute(
                """
                UPDATE items SET
                    nas_rel_path = ?,
                    nas_size_gb = ?,
                    location = ?,
                    local_rel_path = ?,
                    parent_pack = ?,
                    item_type = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    nas_rel_path,
                    nas_size_gb,
                    new_loc,
                    kept_local,
                    new_parent_pack,
                    new_item_type,
                    now,
                    row["id"],
                ),
            )
        conn.commit()
        updated = conn.execute("SELECT * FROM items WHERE id = ?", (row["id"],)).fetchone()
        return row_to_item(updated) if updated else None


def record_playtime(
    item_id: Any = None,
    local_rel_path: str = "",
    romaji_key: str = "",
    added_minutes: Any = 0,
    played_at: Any = None,
) -> Optional[Dict[str, Any]]:
    """Increment playtime for an item and auto-transition unplayed -> playing."""
    try:
        mins = max(0, int(added_minutes or 0))
    except (TypeError, ValueError):
        mins = 0
    try:
        ts = float(played_at) if played_at is not None and str(played_at).strip() != "" else time.time()
    except (TypeError, ValueError):
        ts = time.time()
    now = time.time()

    with _DB_LOCK:
        conn = _get_conn()
        row = _find_item_row(
            conn,
            item_id=item_id,
            local_rel_path=local_rel_path,
            romaji_key=romaji_key,
        )
        if row is None:
            return None

        cur_mins = int(row["play_time_minutes"] or 0)
        new_mins = cur_mins + mins
        cur_status = row["play_status"] or "unplayed"
        new_status = "playing" if (cur_status == "unplayed" and mins > 0) else cur_status

        conn.execute(
            """
            UPDATE items SET
                play_time_minutes = ?,
                last_played_at = ?,
                play_status = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (new_mins, ts, new_status, now, row["id"]),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM items WHERE id = ?", (row["id"],)).fetchone()
        return row_to_item(updated) if updated else None


def safe_save_key(romaji_key: str, item_id: int = 0) -> str:
    """Sanitize romaji_key into a safe directory name under SAVES_DIR."""
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", (romaji_key or "").strip()).strip("_")
    return cleaned or f"item_{item_id}"


def list_item_saves(item_id: int) -> Optional[Dict[str, Any]]:
    """
    Scan <SAVES_DIR>/<safe_save_key>/ for *.zip save backups, sort newest first,
    sync save_backup_count and save_backup_at onto the DB row if changed, and return report.
    """
    item = get_item(item_id)
    if item is None:
        return None

    key = safe_save_key(item["romaji_key"], item_id)
    save_dir = os.path.join(SAVES_DIR, key)
    backups: List[Dict[str, Any]] = []

    if os.path.isdir(save_dir):
        try:
            entries = os.listdir(save_dir)
        except OSError:
            entries = []
        for fn in entries:
            if not fn.lower().endswith(".zip"):
                continue
            full = os.path.join(save_dir, fn)
            if not os.path.isfile(full):
                continue
            try:
                st = os.stat(full)
                sz = st.st_size
                mtime = float(st.st_mtime)
            except OSError:
                continue
            backups.append(
                {
                    "filename": fn,
                    "nas_rel_path": f"00_Manager/saves/{key}/{fn}",
                    "size_kb": round(sz / 1024.0, 1),
                    "created_at": mtime,
                    "created_iso": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime)),
                }
            )

    backups.sort(key=lambda b: (-b["created_at"], b["filename"]))
    new_count = len(backups)
    new_at = backups[0]["created_at"] if backups else 0.0

    if (
        int(item.get("save_backup_count") or 0) != new_count
        or abs(float(item.get("save_backup_at") or 0.0) - new_at) > 1e-3
    ):
        with _DB_LOCK:
            conn = _get_conn()
            conn.execute(
                """
                UPDATE items SET
                    save_backup_count = ?,
                    save_backup_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (new_count, new_at, time.time(), item_id),
            )
            conn.commit()

    return {
        "ok": True,
        "item_id": item_id,
        "save_key": key,
        "saves_rel_dir": f"00_Manager/saves/{key}",
        "backups": backups,
    }


def notify_item_saves(
    item_id: Any = None,
    local_rel_path: str = "",
    romaji_key: str = "",
) -> Optional[Dict[str, Any]]:
    """Locate item and rescan its save backup directory."""
    with _DB_LOCK:
        conn = _get_conn()
        row = _find_item_row(
            conn,
            item_id=item_id,
            local_rel_path=local_rel_path,
            romaji_key=romaji_key,
        )
        if row is None:
            return None
        matched_id = int(row["id"])

    res = list_item_saves(matched_id)
    if res is None:
        return None
    updated_item = get_item(matched_id)
    return {
        "ok": True,
        "item": updated_item,
        "backups": res["backups"],
    }


_EPISODE_NUM_RE = re.compile(r"episode[_\s-]*(\d+)", re.IGNORECASE)
_COLL_SERIES_SUFFIX_RE = re.compile(
    r"(?:_(?:\d+_to_\d+|\d+_and_\d+|\d+in\d+|vol\d+_to_\d+|\d+_pack|pack|collection|trilogy|complete|series|\d+_\d+(?:_fd)?)).*$",
    re.IGNORECASE,
)


def _collection_series_prefix(romaji_key: str) -> str:
    s = (romaji_key or "").strip()
    if not s:
        return ""
    s = _COLL_SERIES_SUFFIX_RE.sub("", s)
    s = re.sub(r"[\s\-]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_").lower()
    return s


def get_duplicates_report() -> Dict[str, Any]:
    """
    Purely READ-ONLY duplicate & space optimization analysis across all items.
    """
    all_items = get_all_items()

    # 1. Both Local & NAS items
    both_items = [it for it in all_items if it["location"] == "both"]
    both_items.sort(key=lambda it: (-it["local_size_gb"], it["id"]))
    local_reclaimable_gb = round(sum(it["local_size_gb"] for it in both_items), 2)

    # 2. VNDB duplicate clusters (excluding collection & tool)
    by_vndb: Dict[str, List[Dict[str, Any]]] = {}
    for it in all_items:
        vid = (it.get("vndb_id") or "").strip()
        if not vid or it.get("item_type") in ("collection", "tool"):
            continue
        by_vndb.setdefault(vid, []).append(it)

    vndb_clusters: List[Dict[str, Any]] = []
    for vid, grp in by_vndb.items():
        if len(grp) < 2:
            continue
        # Do NOT flag distinct numbered episodes inside the same parent_pack
        packs_set = {it.get("parent_pack") or "" for it in grp}
        if (
            len(packs_set) == 1
            and "" not in packs_set
            and all(it.get("item_type") == "series" for it in grp)
        ):
            ep_nums = []
            for it in grp:
                m = _EPISODE_NUM_RE.search(it.get("romaji_key") or "")
                ep_nums.append(m.group(1) if m else None)
            if all(ep is not None for ep in ep_nums) and len(set(ep_nums)) == len(grp):
                continue

        grp_sorted = sorted(
            grp,
            key=lambda it: (-(it["nas_size_gb"] or it["local_size_gb"]), it["id"]),
        )
        sizes = [(it["nas_size_gb"] or it["local_size_gb"]) for it in grp_sorted]
        total_gb = round(sum(sizes), 2)
        max_single = max(sizes) if sizes else 0.0
        reclaimable_gb = round(max(0.0, total_gb - max_single), 2)
        title = next(
            (
                (it["title_cn"] or it["title_jp"] or it["romaji_key"])
                for it in grp_sorted
                if (it["title_cn"] or it["title_jp"] or it["romaji_key"])
            ),
            vid,
        )
        vndb_clusters.append(
            {
                "vndb_id": vid,
                "title": title,
                "count": len(grp_sorted),
                "total_gb": total_gb,
                "reclaimable_gb": reclaimable_gb,
                "items": grp_sorted,
            }
        )

    vndb_clusters.sort(key=lambda c: (-c["reclaimable_gb"], -c["total_gb"], c["vndb_id"]))
    nas_duplicate_reclaimable_gb = round(
        sum(c["reclaimable_gb"] for c in vndb_clusters), 2
    )

    # 3. Collection pack overlaps (same series prefix or standalone copies alongside a pack)
    collections = [it for it in all_items if it.get("item_type") == "collection"]
    coll_by_prefix: Dict[str, List[Dict[str, Any]]] = {}
    for col in collections:
        pref = _collection_series_prefix(col.get("romaji_key") or "")
        if pref:
            coll_by_prefix.setdefault(pref, []).append(col)

    children_count_by_pack: Dict[str, int] = {}
    for it in all_items:
        pp = it.get("parent_pack") or ""
        if pp:
            children_count_by_pack[pp] = children_count_by_pack.get(pp, 0) + 1

    pack_overlaps: List[Dict[str, Any]] = []
    for pref, packs in coll_by_prefix.items():
        pack_keys_l = {(p.get("romaji_key") or "").lower() for p in packs}
        related_items = [
            it
            for it in all_items
            if it.get("item_type") not in ("collection", "tool", "tgz_subitem")
            and (it.get("parent_pack") or "").lower() not in pack_keys_l
            and (
                (it.get("parent_pack") or "").lower() == pref
                or (it.get("romaji_key") or "").lower().startswith(pref + "_")
            )
        ]
        if len(packs) < 2 and not related_items:
            continue

        packs_sorted = sorted(
            packs,
            key=lambda p: (-(p["nas_size_gb"] or p["local_size_gb"]), p["id"]),
        )
        related_sorted = sorted(
            related_items,
            key=lambda r: (-(r["nas_size_gb"] or r["local_size_gb"]), r["id"]),
        )

        pack_sizes = [(p["nas_size_gb"] or p["local_size_gb"]) for p in packs_sorted]
        rel_sizes = [(r["nas_size_gb"] or r["local_size_gb"]) for r in related_sorted]
        total_gb = round(sum(pack_sizes) + sum(rel_sizes), 2)
        max_pack_gb = max(pack_sizes) if pack_sizes else 0.0
        reclaimable_gb = round(max(0.0, total_gb - max_pack_gb), 2)

        pack_desc = " / ".join(
            f"{p['romaji_key']} ({(p['nas_size_gb'] or p['local_size_gb']):.2f} GB, {p['location'].upper()})"
            for p in packs_sorted
        )
        note_parts = [f"合集包重叠：{pack_desc}"]
        if related_sorted:
            note_parts.append(f"另有 {len(related_sorted)} 个同系列独立/分卷条目")
        child_notes = [
            f"{p['romaji_key']} 含 {children_count_by_pack[p['romaji_key']]} 个子项"
            for p in packs_sorted
            if children_count_by_pack.get(p["romaji_key"], 0) > 0
        ]
        if child_notes:
            note_parts.append("；".join(child_notes))

        display_title = (
            packs_sorted[0].get("title_cn")
            or packs_sorted[0].get("title_jp")
            or packs_sorted[0].get("romaji_key")
            or pref
        )
        pack_overlaps.append(
            {
                "series_prefix": pref,
                "title": display_title,
                "packs": packs_sorted,
                "related_items": related_sorted,
                "total_gb": total_gb,
                "reclaimable_gb": reclaimable_gb,
                "note": "；".join(note_parts),
            }
        )

    pack_overlaps.sort(key=lambda o: (-o["reclaimable_gb"], -o["total_gb"], o["series_prefix"]))

    return {
        "ok": True,
        "summary": {
            "both_count": len(both_items),
            "local_reclaimable_gb": local_reclaimable_gb,
            "duplicate_clusters_count": len(vndb_clusters),
            "nas_duplicate_reclaimable_gb": nas_duplicate_reclaimable_gb,
            "pack_overlaps_count": len(pack_overlaps),
        },
        "both_items": both_items,
        "vndb_clusters": vndb_clusters,
        "pack_overlaps": pack_overlaps,
    }
