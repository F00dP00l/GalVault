"""
GalVault NAS & Local inventory scanner (100% Python stdlib).

Strictly READ-ONLY against all game directories and archives outside 00_Manager.
Parses optional 00_Index/GAME_INDEX.md, CONTENTS_AND_PASSWORD.md caches, and
optional user-defined <APP_DATA_DIR>/library_seeds.json (or packs_config.json),
and falls back to reading GNU/USTAR/PAX tar headers inside .tgz files via
gzip.open when needed.
"""

from __future__ import annotations

import gzip
import json
import os
import re
import tarfile
import time
import zipfile
from typing import Any, Dict, List, Optional, Tuple

import db

ARCHIVE_EXTS = {".zip", ".rar", ".7z", ".iso", ".tar", ".tgz", ".gz"}

_ENGINE_SUBDIRS = {
    "data",
    "savedata",
    "save",
    "plugin",
    "dll",
    "bgm",
    "voice",
    "movie",
    "pac",
    "renpy",
    "lib",
    "game",
    "www",
    "bepinex",
    "monobleedingedge",
}
_INNER_ARCHIVE_EXTS = {".rar", ".7z", ".zip"}

_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _strip_md_code(cell: str) -> str:
    s = cell.strip()
    if s.startswith("`") and s.endswith("`") and len(s) >= 2:
        s = s[1:-1]
    return s.strip()


def _extract_password_from_text(text: str) -> str:
    if not text:
        return ""
    m = re.search(r"(?:密码|password|pw)[:：]\s*`?([^\s`；;，,。)]+)`?", text, flags=re.IGNORECASE)
    if m:
        return m.group(1).strip()
    m = re.search(r"(?:^|[_\-\s])PW([A-Za-z0-9]+)(?:$|[_\-\s.])", text)
    if m:
        return m.group(1).strip()
    return ""


def load_library_seeds(app_data_dir: Optional[str] = None) -> Dict[str, Any]:
    """
    Load optional user-defined pack metadata, local sub-game seeds, and archive
    passwords from <APP_DATA_DIR>/library_seeds.json (or packs_config.json).
    Returns normalized dicts: {"packs": ..., "local_titles": ..., "passwords": ...}.
    """
    base_dir = app_data_dir or db.APP_DATA_DIR
    packs: Dict[str, Dict[str, str]] = {}
    local_titles: Dict[str, Tuple[str, str, str]] = {}
    passwords: Dict[str, str] = {}

    candidate_paths = [
        os.path.join(base_dir, "packs_config.json"),
        os.path.join(base_dir, "library_seeds.json"),
    ]
    custom_path = os.environ.get("GAL_SEEDS_FILE", "").strip()
    if custom_path:
        candidate_paths.append(custom_path)

    for cfg_path in candidate_paths:
        if not os.path.isfile(cfg_path):
            continue
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue

        raw_packs = data.get("packs")
        if isinstance(raw_packs, dict):
            for pack_name, cfg in raw_packs.items():
                if isinstance(cfg, dict):
                    packs[str(pack_name)] = {
                        "short": str(cfg.get("short") or ""),
                        "developer": str(cfg.get("developer") or ""),
                        "password": str(cfg.get("password") or ""),
                    }
                    if cfg.get("password"):
                        passwords[str(pack_name)] = str(cfg["password"])

        raw_titles = data.get("local_titles")
        if isinstance(raw_titles, dict):
            for key, val in raw_titles.items():
                if isinstance(val, dict):
                    local_titles[str(key)] = (
                        str(val.get("title_cn") or ""),
                        str(val.get("title_jp") or ""),
                        str(val.get("developer") or ""),
                    )
                elif isinstance(val, (list, tuple)) and len(val) >= 2:
                    local_titles[str(key)] = (
                        str(val[0] or ""),
                        str(val[1] or ""),
                        str(val[2] or "") if len(val) > 2 else "",
                    )

        raw_pws = data.get("passwords")
        if isinstance(raw_pws, dict):
            for key, pw in raw_pws.items():
                if pw is not None and str(pw).strip():
                    passwords[str(key)] = str(pw).strip()

    return {
        "packs": packs,
        "local_titles": local_titles,
        "passwords": passwords,
    }


def parse_game_index(gal_root: str) -> Dict[str, Any]:
    """
    Parse optional <GAL_ROOT>/00_Index/GAME_INDEX.md for seed mappings of Local
    and NAS items as well as archive passwords.
    """
    index_path = os.path.join(gal_root, "00_Index", "GAME_INDEX.md")
    local_seeds: Dict[str, Dict[str, str]] = {}
    nas_seeds: Dict[str, Dict[str, str]] = {}
    passwords: Dict[str, str] = {}

    if not os.path.isfile(index_path):
        return {"local": local_seeds, "nas": nas_seeds, "passwords": passwords}

    try:
        with open(index_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return {"local": local_seeds, "nas": nas_seeds, "passwords": passwords}

    section = ""
    for raw_line in lines:
        line = raw_line.strip()
        if line.startswith("## "):
            low = line.lower()
            if "本机" in line or "local" in low:
                section = "local"
            elif "nas" in low or "远端" in line or "archive" in low:
                section = "nas"
            elif "密码" in line or "password" in low:
                section = "passwords"
            continue

        if section == "passwords" and line.startswith("- "):
            pw = _extract_password_from_text(line)
            if pw:
                m_path = re.search(r"`([^`]+)`", line)
                if m_path:
                    key = m_path.group(1).replace("\\", "/").strip("/")
                    passwords[key] = pw
                    passwords[os.path.basename(key)] = pw
            continue

        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 3:
            continue
        # Skip header & separator rows
        if cells[0].startswith(":---") or cells[0].startswith("---") or "中文名" in cells[1]:
            continue

        key = _strip_md_code(cells[0]).replace("\\", "/").strip("/")
        if not key:
            continue
        title_cn = cells[1].strip()
        title_jp = cells[2].strip() if len(cells) > 2 else ""
        notes = cells[4].strip() if len(cells) > 4 else ""
        pw = _extract_password_from_text(notes) or _extract_password_from_text(key)

        seed = {
            "title_cn": title_cn,
            "title_jp": title_jp,
            "notes": notes,
            "password": pw,
        }
        if section == "local":
            local_seeds[key] = seed
        elif section == "nas":
            nas_seeds[key] = seed

    return {"local": local_seeds, "nas": nas_seeds, "passwords": passwords}


def parse_pack_contents_md(pack_dir: str) -> Tuple[Dict[str, str], str]:
    """
    Parse optional CONTENTS_AND_PASSWORD.md inside a .tgz pack folder.
    Supports both 4-column tables (subdir | fn | inner_name | size) and
    3-column tables (fn | inner_name | size).
    Returns (cache_map, password).
    """
    md_path = os.path.join(pack_dir, "CONTENTS_AND_PASSWORD.md")
    cache: Dict[str, str] = {}
    password = ""
    if not os.path.isfile(md_path):
        return cache, password

    try:
        with open(md_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return cache, password

    for raw_line in lines:
        line = raw_line.strip()
        if not password and ("密码" in line or "password" in line.lower()):
            pw = _extract_password_from_text(line)
            if pw:
                password = pw
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 3:
            continue
        if (
            cells[0].startswith(":---")
            or cells[0].startswith("---")
            or "压缩包名" in line
            or "编号文件" in line
        ):
            continue

        if len(cells) >= 4:
            subdir = _strip_md_code(cells[0]).replace("\\", "/").strip("/")
            fn = _strip_md_code(cells[1])
            inner = _strip_md_code(cells[2])
            if fn and inner:
                cache[f"{subdir}/{fn}"] = inner
                cache[fn] = inner
        else:
            fn = _strip_md_code(cells[0])
            inner = _strip_md_code(cells[1])
            if fn and inner:
                cache[fn] = inner

    return cache, password


def _decode_tar_bytes(raw: bytes) -> str:
    raw = raw.split(b"\x00", 1)[0].strip()
    for enc in ("utf-8", "cp932", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def peek_tgz_first_member(tgz_path: str) -> str:
    """
    Fast read-only inspection of the first 512~2048 bytes of a .tgz archive
    using gzip.open, handling GNU tar ././@LongLink and PAX headers.
    """
    try:
        with gzip.open(tgz_path, "rb") as gz:
            header = gz.read(512)
            if len(header) < 512:
                return ""
            typeflag = header[156:157]
            if typeflag == b"L":
                # GNU tar LongLink: filename stored in the following data blocks
                size_str = header[124:136].split(b"\x00", 1)[0].strip()
                try:
                    size = int(size_str, 8)
                except ValueError:
                    size = 0
                if 0 < size <= 4096:
                    padded = ((size + 511) // 512) * 512
                    name_data = gz.read(padded)[:size]
                    name = _decode_tar_bytes(name_data)
                    return os.path.basename(name.strip("/"))
            elif typeflag == b"x":
                # PAX extended header
                size_str = header[124:136].split(b"\x00", 1)[0].strip()
                try:
                    size = int(size_str, 8)
                except ValueError:
                    size = 0
                if 0 < size <= 4096:
                    padded = ((size + 511) // 512) * 512
                    pax_data = gz.read(padded)[:size].decode("utf-8", errors="replace")
                    m = re.search(r"path=([^\n]+)", pax_data)
                    if m:
                        return os.path.basename(m.group(1).strip().strip("/"))
                header = gz.read(512)
                if len(header) < 512:
                    return ""

            name_part = _decode_tar_bytes(header[0:100])
            prefix_part = _decode_tar_bytes(header[345:500])
            full = f"{prefix_part}/{name_part}" if prefix_part else name_part
            return os.path.basename(full.strip("/"))
    except Exception:
        return ""


def parse_tgz_inner_name(inner_name: str) -> Dict[str, str]:
    """
    Parse inner archive filename such as:
      [040428][CH] CLANNAD Full Voice.7z
      [091015][CH] シュタインズ・ゲート + 命运石之门.7z
    Extracts released (YYYY-MM-DD), title_jp, and title_cn (when present).
    """
    if not inner_name:
        return {"released": "", "title_jp": "", "title_cn": ""}

    s = inner_name.strip()
    released = ""

    # 1. Extract leading [YYMMDD]
    m_date = re.match(r"^\s*\[(\d{2})(\d{2})(\d{2})\]\s*", s)
    if m_date:
        yy, mm, dd = int(m_date.group(1)), int(m_date.group(2)), int(m_date.group(3))
        year = 1900 + yy if yy >= 80 else 2000 + yy
        if 1 <= mm <= 12 and 1 <= dd <= 31:
            released = f"{year:04d}-{mm:02d}-{dd:02d}"
        s = s[m_date.end():]

    # 2. Strip leading bracket tags like [CH], [JP], [Key]
    while True:
        m_tag = re.match(r"^\s*\[[^\]]+\]\s*", s)
        if not m_tag:
            break
        s = s[m_tag.end():]

    # 3. Strip leading platform/release tokens (PC, TY, AZ, IOS)
    s = re.sub(r"^(?:(?:PC|TY|AZ|IOS)\s+)+", "", s)

    # 4. Strip archive extension
    s = re.sub(r"\.(?:7z|rar|zip|tar|tgz)$", "", s, flags=re.IGNORECASE).strip()

    # 5. Strip trailing translation / group / edition noise iteratively
    trailing_patterns = [
        r"(?:\s+|^)(?:AI(?:&云翻|汉化修图)?|云翻|官中|汉化硬盘版|特典|DLC|0)$",
        r"\s+[^\s]*汉化(?:&AI)?$",
        r"(?:\s+|(?<=[^\s]))DVDエディション$",
        r"(?:\s+|(?<=[^\s]))DVD$",
    ]
    for _ in range(5):
        prev = s
        for pat in trailing_patterns:
            s = re.sub(pat, "", s, flags=re.IGNORECASE).strip()
        if s == prev:
            break

    s = re.sub(r"\s{2,}", " ", s).strip()

    # 6. Detect generic bilingual entries separated by " + ", " / ", or " | "
    title_jp = s
    title_cn = ""

    m_bi = re.match(
        r"^(.+?)\s+(?:\+|/|\|)\s+([^\u3040-\u30ff]*[\u4e00-\u9fff][^\u3040-\u30ff]*)$",
        s,
    )
    if m_bi and _KANA_RE.search(m_bi.group(1)):
        title_jp = m_bi.group(1).strip()
        title_cn = m_bi.group(2).strip().replace("_", " ")
    else:
        # If there is no Japanese kana at all and it contains CJK, mirror to title_cn as well
        if _CJK_RE.search(s) and not _KANA_RE.search(s):
            title_cn = s

    return {
        "released": released,
        "title_jp": title_jp,
        "title_cn": title_cn,
    }


def _fix_zip_filename(info: zipfile.ZipInfo) -> str:
    name = info.filename
    if info.flag_bits & 0x800:
        return name
    try:
        raw = name.encode("cp437")
    except UnicodeEncodeError:
        return name
    for enc in ("utf-8", "gbk", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return name


def _is_engine_subdir(name: str) -> bool:
    low = name.strip().lower()
    return low in _ENGINE_SUBDIRS or low.endswith("_data")


def inspect_archive_subitems(full_archive_path: str) -> Optional[List[Dict[str, Any]]]:
    """
    Inspect a multi-game archive (.zip, .tar, .tgz, .tar.gz) using stdlib only.
    Returns None for unsupported formats (.rar, .7z, etc.) so callers can delegate
    to the Windows Local Agent. Returns a list of subitem dicts only when >= 2
    genuine sub-game folders or inner archives exist; otherwise returns [].
    """
    if not full_archive_path or not os.path.isfile(full_archive_path):
        return None

    low_path = full_archive_path.lower()
    raw_entries: List[Tuple[List[str], bool, int]] = []

    if low_path.endswith(".zip"):
        try:
            with zipfile.ZipFile(full_archive_path, "r") as zf:
                for info in zf.infolist():
                    raw_name = _fix_zip_filename(info)
                    clean = raw_name.replace("\\", "/").lstrip("./").strip("/")
                    if not clean:
                        continue
                    parts = [p for p in clean.split("/") if p and p != "."]
                    if not parts or parts[0] == "__MACOSX":
                        continue
                    raw_entries.append((parts, info.is_dir(), int(info.file_size or 0)))
        except Exception:
            return []
    elif low_path.endswith((".tar", ".tgz", ".tar.gz")):
        try:
            with tarfile.open(full_archive_path, "r:*") as tf:
                for member in tf.getmembers():
                    clean = (member.name or "").replace("\\", "/").lstrip("./").strip("/")
                    if not clean:
                        continue
                    parts = [p for p in clean.split("/") if p and p != "."]
                    if not parts or parts[0] == "__MACOSX":
                        continue
                    raw_entries.append((parts, member.isdir(), int(member.size or 0)))
        except Exception:
            return []
    else:
        return None

    if not raw_entries:
        return []

    # Strip a single common outer directory if all entries share one root folder
    prefix_chain: List[str] = []
    top_names = {parts[0] for parts, _, _ in raw_entries}
    if len(top_names) == 1 and any(len(parts) > 1 for parts, _, _ in raw_entries):
        outer = next(iter(top_names))
        prefix_chain.append(outer)
        stripped: List[Tuple[List[str], bool, int]] = []
        for parts, is_dir, sz in raw_entries:
            if len(parts) > 1:
                stripped.append((parts[1:], is_dir, sz))
        raw_entries = stripped

    if not raw_entries:
        return []

    folder_bytes: Dict[str, int] = {}
    inner_archives: Dict[str, Tuple[str, int]] = {}

    for parts, is_dir, sz in raw_entries:
        top = parts[0]
        if len(parts) == 1 and not is_dir:
            ext = os.path.splitext(top)[1].lower()
            if ext in _INNER_ARCHIVE_EXTS:
                stem = os.path.splitext(top)[0]
                inner_archives[top] = (stem, sz)
        else:
            if _is_engine_subdir(top):
                continue
            folder_bytes[top] = folder_bytes.get(top, 0) + (0 if is_dir else sz)

    subitems: List[Dict[str, Any]] = []
    for folder_name, b_sum in folder_bytes.items():
        sub_path = "/".join(prefix_chain + [folder_name])
        subitems.append(
            {
                "name": folder_name,
                "sub_path": sub_path,
                "size_gb": round(b_sum / (1024 ** 3), 2),
                "is_inner_archive": False,
            }
        )

    for fn, (stem, sz) in inner_archives.items():
        sub_path = "/".join(prefix_chain + [fn])
        subitems.append(
            {
                "name": stem or fn,
                "sub_path": sub_path,
                "size_gb": round(sz / (1024 ** 3), 2),
                "is_inner_archive": True,
            }
        )

    if len(subitems) < 2:
        return []

    subitems.sort(key=lambda x: x["name"].lower())
    return subitems


def _file_size_gb(path: str) -> float:
    try:
        return round(os.path.getsize(path) / (1024 ** 3), 2)
    except OSError:
        return 0.0


def _scan_tgz_pack(
    pack_dir: str,
    pack_name: str,
    nas_seeds: Dict[str, Dict[str, str]],
    known_passwords: Dict[str, str],
    pack_defs: Dict[str, Dict[str, str]],
) -> List[Dict[str, Any]]:
    """Scan a .tgz pack folder inside 01_Mega_Collections."""
    entries: List[Dict[str, Any]] = []
    pack_rel = f"01_Mega_Collections/{pack_name}"
    cfg = pack_defs.get(pack_name, {})
    pack_short = cfg.get("short") or re.sub(r"[^A-Za-z0-9]", "", pack_name)
    pack_dev = cfg.get("developer", "")
    cache_map, md_password = parse_pack_contents_md(pack_dir)
    pack_password = (
        md_password
        or cfg.get("password")
        or known_passwords.get(pack_name)
        or known_passwords.get(pack_rel)
        or ""
    )

    tgz_files: List[Tuple[int, str, str, str]] = []
    total_bytes = 0

    for root, dirs, files in os.walk(pack_dir):
        dirs.sort()
        files.sort()
        for fn in files:
            if not fn.lower().endswith(".tgz"):
                continue
            full_path = os.path.join(root, fn)
            rel_inside = os.path.relpath(full_path, pack_dir).replace("\\", "/")
            try:
                sz = os.path.getsize(full_path)
            except OSError:
                sz = 0
            total_bytes += sz
            stem = os.path.splitext(fn)[0]
            num = int(stem) if stem.isdigit() else 999999
            tgz_files.append((num, fn, rel_inside, full_path))

    # 1. Parent collection entry
    seed = nas_seeds.get(pack_rel, {})
    entries.append(
        {
            "romaji_key": pack_name,
            "title_cn": seed.get("title_cn") or pack_name,
            "title_jp": seed.get("title_jp") or "",
            "title_en": pack_name.replace("_", " "),
            "item_type": "collection",
            "nas_rel_path": pack_rel,
            "nas_size_gb": round(total_bytes / (1024 ** 3), 2),
            "parent_pack": "",
            "inner_archive_name": "",
            "password": pack_password or seed.get("password", ""),
            "developer": pack_dev,
            "released": "",
            "notes": seed.get("notes") or f"共 {len(tgz_files)} 个 .tgz 子包",
        }
    )

    # 2. Individual .tgz subitems
    tgz_files.sort(key=lambda t: (t[0], t[1]))
    for num, fn, rel_inside, full_path in tgz_files:
        nas_rel_path = f"{pack_rel}/{rel_inside}"
        inner_name = cache_map.get(rel_inside) or cache_map.get(fn) or ""
        if not inner_name:
            inner_name = peek_tgz_first_member(full_path)

        parsed = parse_tgz_inner_name(inner_name)
        stem = os.path.splitext(fn)[0]
        if stem.isdigit():
            romaji_key = f"{pack_short}_{int(stem):03d}"
        else:
            romaji_key = f"{pack_short}_{stem}"

        entries.append(
            {
                "romaji_key": romaji_key,
                "title_cn": parsed["title_cn"],
                "title_jp": parsed["title_jp"],
                "title_en": "",
                "item_type": "tgz_subitem",
                "nas_rel_path": nas_rel_path,
                "nas_size_gb": _file_size_gb(full_path),
                "parent_pack": pack_name,
                "inner_archive_name": inner_name,
                "password": pack_password,
                "developer": pack_dev,
                "released": parsed["released"],
                "notes": f"来自 {pack_name}/{rel_inside}",
            }
        )

    return entries


def scan_nas(gal_root: Optional[str] = None) -> Dict[str, Any]:
    """
    Scan the NAS directory structure (01_Mega_Collections, 02_Series,
    03_Single_Games, 04_Tools_and_Media) strictly read-only and upsert into SQLite.
    """
    root = gal_root or db.GAL_ROOT
    if not os.path.isdir(root):
        return {
            "ok": False,
            "scanned": 0,
            "error": f"GAL_ROOT not accessible: {root}",
            "stats": db.get_stats(),
        }

    index_data = parse_game_index(root)
    ext_seeds = load_library_seeds()
    nas_seeds: Dict[str, Dict[str, str]] = index_data["nas"]
    pack_defs: Dict[str, Dict[str, str]] = ext_seeds["packs"]

    known_passwords: Dict[str, str] = {}
    known_passwords.update(ext_seeds["passwords"])
    known_passwords.update(index_data["passwords"])

    entries: List[Dict[str, Any]] = []
    scanned_any_dir = False

    # 1. 01_Mega_Collections
    mega_dir = os.path.join(root, "01_Mega_Collections")
    if os.path.isdir(mega_dir):
        scanned_any_dir = True
        for name in sorted(os.listdir(mega_dir)):
            full = os.path.join(mega_dir, name)
            if os.path.isdir(full):
                entries.extend(
                    _scan_tgz_pack(full, name, nas_seeds, known_passwords, pack_defs)
                )
            elif os.path.isfile(full):
                ext = os.path.splitext(name)[1].lower()
                if ext not in ARCHIVE_EXTS:
                    continue
                rel = f"01_Mega_Collections/{name}"
                seed = nas_seeds.get(rel, {})
                romaji_key = os.path.splitext(name)[0]
                pw = (
                    seed.get("password")
                    or _extract_password_from_text(name)
                    or known_passwords.get(rel, "")
                    or known_passwords.get(name, "")
                    or known_passwords.get(romaji_key, "")
                )
                entries.append(
                    {
                        "romaji_key": romaji_key,
                        "title_cn": seed.get("title_cn") or "",
                        "title_jp": seed.get("title_jp") or "",
                        "title_en": "",
                        "item_type": "collection",
                        "nas_rel_path": rel,
                        "nas_size_gb": _file_size_gb(full),
                        "parent_pack": "",
                        "inner_archive_name": "",
                        "password": pw,
                        "developer": "",
                        "released": "",
                        "notes": seed.get("notes") or "",
                    }
                )

    # 2. 02_Series/<SeriesName>/<Archive>
    series_dir = os.path.join(root, "02_Series")
    if os.path.isdir(series_dir):
        scanned_any_dir = True
        for series_name in sorted(os.listdir(series_dir)):
            s_full = os.path.join(series_dir, series_name)
            if not os.path.isdir(s_full):
                continue
            for fn in sorted(os.listdir(s_full)):
                f_full = os.path.join(s_full, fn)
                if not os.path.isfile(f_full):
                    continue
                ext = os.path.splitext(fn)[1].lower()
                if ext not in ARCHIVE_EXTS:
                    continue
                rel = f"02_Series/{series_name}/{fn}"
                seed = nas_seeds.get(rel, {})
                romaji_key = os.path.splitext(fn)[0]
                pw = (
                    seed.get("password")
                    or _extract_password_from_text(fn)
                    or known_passwords.get(rel, "")
                    or known_passwords.get(fn, "")
                    or known_passwords.get(series_name, "")
                )
                entries.append(
                    {
                        "romaji_key": romaji_key,
                        "title_cn": seed.get("title_cn") or "",
                        "title_jp": seed.get("title_jp") or "",
                        "title_en": "",
                        "item_type": "series",
                        "nas_rel_path": rel,
                        "nas_size_gb": _file_size_gb(f_full),
                        "parent_pack": series_name,
                        "inner_archive_name": "",
                        "password": pw,
                        "developer": "",
                        "released": "",
                        "notes": seed.get("notes") or "",
                    }
                )

    # 3. 03_Single_Games/<Archive>
    single_dir = os.path.join(root, "03_Single_Games")
    if os.path.isdir(single_dir):
        scanned_any_dir = True
        for fn in sorted(os.listdir(single_dir)):
            f_full = os.path.join(single_dir, fn)
            if not os.path.isfile(f_full):
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext not in ARCHIVE_EXTS:
                continue
            rel = f"03_Single_Games/{fn}"
            seed = nas_seeds.get(rel, {})
            romaji_key = os.path.splitext(fn)[0]
            pw = (
                seed.get("password")
                or _extract_password_from_text(fn)
                or known_passwords.get(rel, "")
                or known_passwords.get(fn, "")
                or known_passwords.get(romaji_key, "")
            )
            entries.append(
                {
                    "romaji_key": romaji_key,
                    "title_cn": seed.get("title_cn") or "",
                    "title_jp": seed.get("title_jp") or "",
                    "title_en": "",
                    "item_type": "single",
                    "nas_rel_path": rel,
                    "nas_size_gb": _file_size_gb(f_full),
                    "parent_pack": "",
                    "inner_archive_name": "",
                    "password": pw,
                    "developer": "",
                    "released": "",
                    "notes": seed.get("notes") or "",
                }
            )

    # 4. 04_Tools_and_Media/<Archive>
    tools_dir = os.path.join(root, "04_Tools_and_Media")
    if os.path.isdir(tools_dir):
        scanned_any_dir = True
        for fn in sorted(os.listdir(tools_dir)):
            f_full = os.path.join(tools_dir, fn)
            if not os.path.isfile(f_full):
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext not in ARCHIVE_EXTS:
                continue
            rel = f"04_Tools_and_Media/{fn}"
            seed = nas_seeds.get(rel, {})
            romaji_key = os.path.splitext(fn)[0]
            pw = (
                seed.get("password")
                or _extract_password_from_text(fn)
                or known_passwords.get(rel, "")
                or known_passwords.get(fn, "")
            )
            entries.append(
                {
                    "romaji_key": romaji_key,
                    "title_cn": seed.get("title_cn") or "",
                    "title_jp": seed.get("title_jp") or "",
                    "title_en": "",
                    "item_type": "tool",
                    "nas_rel_path": rel,
                    "nas_size_gb": _file_size_gb(f_full),
                    "parent_pack": "",
                    "inner_archive_name": "",
                    "password": pw,
                    "developer": "",
                    "released": "",
                    "notes": seed.get("notes") or "",
                }
            )

    count = db.upsert_nas_items(entries, prune_missing=scanned_any_dir)
    db.set_meta("last_scan_at", str(int(time.time())))
    return {
        "ok": True,
        "scanned": count,
        "stats": db.get_stats(),
    }


def sync_local_inventory(payload: Dict[str, Any], gal_root: Optional[str] = None) -> Dict[str, Any]:
    """
    Process POST /api/local/sync payload from the Windows PC local agent.
    Enriches local items with seeds from optional GAME_INDEX.md and
    <APP_DATA_DIR>/library_seeds.json, links matching NAS archives as
    location='both', and removes stale local entries.
    """
    root = gal_root or db.GAL_ROOT
    index_data = parse_game_index(root)
    ext_seeds = load_library_seeds()
    local_seeds: Dict[str, Dict[str, str]] = index_data["local"]
    title_seeds: Dict[str, Tuple[str, str, str]] = ext_seeds["local_titles"]

    known_passwords: Dict[str, str] = {}
    known_passwords.update(ext_seeds["passwords"])
    known_passwords.update(index_data["passwords"])

    local_root = str(payload.get("local_root") or "")
    raw_items = payload.get("items") or []
    if not isinstance(raw_items, list):
        raw_items = []

    enriched: List[Dict[str, Any]] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        local_rel_path = str(raw.get("local_rel_path") or "").replace("\\", "/").strip("/")
        if not local_rel_path:
            continue
        romaji_key = str(raw.get("romaji_key") or os.path.basename(local_rel_path)).strip()
        parent_pack = str(raw.get("parent_pack") or "").strip()
        if not parent_pack and "/" in local_rel_path:
            parent_pack = local_rel_path.split("/", 1)[0]

        seed = local_seeds.get(local_rel_path) or local_seeds.get(romaji_key) or {}
        sub_seed = title_seeds.get(romaji_key) or title_seeds.get(local_rel_path)

        title_cn = str(raw.get("title_cn") or seed.get("title_cn") or (sub_seed[0] if sub_seed else ""))
        title_jp = str(raw.get("title_jp") or seed.get("title_jp") or (sub_seed[1] if sub_seed else ""))
        title_en = str(raw.get("title_en") or "")
        developer = str(raw.get("developer") or (sub_seed[2] if sub_seed else ""))
        notes = str(raw.get("notes") or seed.get("notes") or "")
        password = str(raw.get("password") or seed.get("password") or "")

        if not password:
            password = (
                known_passwords.get(local_rel_path)
                or known_passwords.get(romaji_key)
                or known_passwords.get(parent_pack)
                or _extract_password_from_text(notes)
                or _extract_password_from_text(romaji_key)
                or ""
            )

        item_type = str(raw.get("item_type") or "").strip().lower()
        if not item_type:
            if local_rel_path.startswith("_Tools") or parent_pack == "_Tools":
                item_type = "tool"
            elif parent_pack:
                item_type = "series"
            elif romaji_key.endswith("_Collection") or romaji_key.endswith("_Pack"):
                item_type = "collection"
            else:
                item_type = "single"

        enriched.append(
            {
                "romaji_key": romaji_key,
                "local_rel_path": local_rel_path,
                "parent_pack": parent_pack,
                "local_exes": raw.get("local_exes") or [],
                "local_size_gb": float(raw.get("local_size_gb") or 0.0),
                "item_type": item_type,
                "title_cn": title_cn,
                "title_jp": title_jp,
                "title_en": title_en,
                "developer": developer,
                "password": password,
                "notes": notes,
            }
        )

    synced = db.upsert_local_items(enriched, local_root=local_root)
    return {
        "ok": True,
        "synced": synced,
        "stats": db.get_stats(),
    }
