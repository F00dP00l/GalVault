"""
GalVault metadata & cover scraper using VNDB Kana API v2 and Bangumi API v0.
100% Python 3.10+ Standard Library ONLY (urllib.request, json, re, threading).
"""

from __future__ import annotations

import gzip
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

import db

VNDB_API_URL = "https://api.vndb.org/kana/vn"
BGM_SEARCH_URL = "https://api.bgm.tv/v0/search/subjects"

VNDB_FIELDS = (
    "id,title,alttitle,titles.lang,titles.title,titles.official,"
    "released,rating,votecount,description,"
    "image.url,image.sexual,image.violence,"
    "developers.name,developers.original,"
    "tags.name,tags.rating,tags.spoiler"
)

USER_AGENT_VNDB = "GalVault/1.0"
USER_AGENT_BGM = "GalVault/1.0 (https://github.com/galvault/app)"

_BATCH_LOCK = threading.Lock()
_BATCH_STOP_EVENT = threading.Event()
_BATCH_THREAD: Optional[threading.Thread] = None
_BATCH_STATUS: Dict[str, Any] = {
    "running": False,
    "done": 0,
    "total": 0,
    "current_title": "",
    "succeeded": 0,
    "failed": 0,
}

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")


def _http_request(
    url: str,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 15,
) -> bytes:
    req_headers = {"Accept-Encoding": "gzip"}
    if headers:
        req_headers.update(headers)

    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding", "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return raw


def _http_json(
    url: str,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 15,
) -> Any:
    raw = _http_request(url, method=method, payload=payload, headers=headers, timeout=timeout)
    return json.loads(raw.decode("utf-8", errors="replace"))


def strip_bbcode(text: str) -> str:
    """Clean VNDB BBCode markup from descriptions."""
    if not text:
        return ""
    s = text.replace("\r\n", "\n")
    s = re.sub(r"\[spoiler\].*?\[/spoiler\]", "", s, flags=re.IGNORECASE | re.DOTALL)
    s = re.sub(r"\[url=[^\]]*\](.*?)\[/url\]", r"\1", s, flags=re.IGNORECASE | re.DOTALL)
    s = re.sub(r"\[/?(?:b|i|u|s|raw|quote|code|spoiler|url)\]", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def clean_search_query(text: str) -> str:
    """Strip edition suffixes, version numbers, and brackets for cleaner API queries."""
    if not text:
        return ""
    s = text.strip()
    s = re.sub(r"\.(?:zip|rar|7z|tgz|iso)$", "", s, flags=re.IGNORECASE)
    # Remove parenthesized notes like （汉化版） or (Full Voice)
    s = re.sub(r"（[^）]*）", " ", s)
    s = re.sub(r"\([^)]*\)", " ", s)
    # Strip common edition/version suffixes
    suffixes = [
        r"\bEXTENDED\s+EDITION\b",
        r"\bUltra\s+Edition\b",
        r"\bPerfect\s+Edition\b",
        r"\bFull\s+Voice\b",
        r"\bHD\s*REMASTER\b",
        r"HDリマスター",
        r"DVDエディション",
        r"豪華版",
        r"豪华版",
        r"通常版",
        r"初回版",
        r"限定版",
        r"ミニファンディスク",
        r"体験版",
        r"体验版",
        r"全语音版",
        r"官中版",
        r"汉化版",
        r"补丁版",
        r"无密码版",
        r"本篇",
        r"\bHD\b",
        r"\bISO\b",
        r"\bv\d+(?:\.\d+)*\b",
        r"\bPW\w+\b",
    ]
    for pat in suffixes:
        s = re.sub(pat, " ", s, flags=re.IGNORECASE)
    s = s.replace("_", " ")
    s = re.sub(r"\s+", " ", s).strip(" -~～〜:：")
    return s


def _base_title_query(text: str) -> str:
    """Return the main title before subtitle separators like ～ / 〜 / - / ：."""
    if not text:
        return ""
    parts = re.split(r"\s*[～〜―—]\s*|\s+-\s+|\s*[:：]\s*", text, maxsplit=1)
    base = parts[0].strip()
    if len(base) >= 2 and base != text:
        return base
    return ""


def _parse_vndb_result(res: Dict[str, Any]) -> Dict[str, Any]:
    titles = res.get("titles") or []
    title_jp = res.get("alttitle") or ""
    title_cn = ""

    # Prefer official ja / zh-Hans / zh-Hant titles
    for t in titles:
        lang = t.get("lang") or ""
        t_val = t.get("title") or ""
        if not t_val:
            continue
        if lang == "ja" and (not title_jp or t.get("official")):
            title_jp = t_val
        elif lang == "zh-Hans" and (not title_cn or t.get("official")):
            title_cn = t_val
    if not title_cn:
        for t in titles:
            if t.get("lang") == "zh-Hant" and t.get("title"):
                title_cn = t["title"]
                break

    devs = res.get("developers") or []
    developer = ""
    if devs and isinstance(devs[0], dict):
        developer = devs[0].get("original") or devs[0].get("name") or ""

    released = res.get("released") or ""
    if released.upper() == "TBA":
        released = ""

    raw_rating = res.get("rating")
    rating = round(float(raw_rating) / 10.0, 2) if raw_rating is not None else 0.0
    votecount = int(res.get("votecount") or 0)

    img = res.get("image") or {}
    cover_url = img.get("url") or ""
    sexual = float(img.get("sexual") or 0.0)
    violence = float(img.get("violence") or 0.0)
    is_nsfw = 1 if (sexual >= 1.0 or violence >= 1.0) else 0

    raw_tags = res.get("tags") or []
    non_spoiler = [
        t for t in raw_tags if isinstance(t, dict) and int(t.get("spoiler") or 0) == 0 and t.get("name")
    ]
    non_spoiler.sort(key=lambda t: float(t.get("rating") or 0.0), reverse=True)
    tags = [str(t["name"]) for t in non_spoiler[:10]]

    return {
        "source": "vndb",
        "ext_id": str(res.get("id") or ""),
        "title": str(res.get("title") or ""),
        "title_jp": str(title_jp or ""),
        "title_cn": str(title_cn or ""),
        "developer": str(developer),
        "released": str(released),
        "rating": rating,
        "votecount": votecount,
        "cover_remote_url": str(cover_url),
        "description": strip_bbcode(str(res.get("description") or "")),
        "tags": tags,
        "is_nsfw_cover": is_nsfw,
    }


def _extract_bgm_developer(infobox: Any) -> str:
    if not isinstance(infobox, list):
        return ""
    for entry in infobox:
        if not isinstance(entry, dict):
            continue
        key = str(entry.get("key") or "")
        if key in ("开发", "开发商", "发行", "制作", "游戏开发"):
            val = entry.get("value")
            if isinstance(val, str) and val.strip():
                return val.strip()
            if isinstance(val, list):
                vals = [str(x.get("v") or "") for x in val if isinstance(x, dict) and x.get("v")]
                if vals:
                    return " / ".join(vals)
    return ""


def _parse_bangumi_result(res: Dict[str, Any]) -> Dict[str, Any]:
    name_jp = str(res.get("name") or "")
    name_cn = str(res.get("name_cn") or "")
    rating_obj = res.get("rating") or {}
    score = res.get("score")
    if score is None and isinstance(rating_obj, dict):
        score = rating_obj.get("score")
    rating = round(float(score or 0.0), 2)
    votecount = int(rating_obj.get("total") or 0) if isinstance(rating_obj, dict) else 0

    images = res.get("images") or {}
    cover_url = images.get("large") or images.get("common") or images.get("medium") or ""

    raw_tags = res.get("tags") or []
    tags = [str(t["name"]) for t in raw_tags[:10] if isinstance(t, dict) and t.get("name")]

    return {
        "source": "bangumi",
        "ext_id": str(res.get("id") or ""),
        "title": name_cn or name_jp,
        "title_jp": name_jp,
        "title_cn": name_cn,
        "developer": _extract_bgm_developer(res.get("infobox")),
        "released": str(res.get("date") or ""),
        "rating": rating,
        "votecount": votecount,
        "cover_remote_url": str(cover_url),
        "description": str(res.get("summary") or "").strip(),
        "tags": tags,
        "is_nsfw_cover": 1,
    }


def search_vndb(query: str, limit: int = 8) -> List[Dict[str, Any]]:
    """Query VNDB Kana API v2 for visual novels matching query."""
    q = (query or "").strip()
    if not q:
        return []
    payload = {
        "filters": ["search", "=", q],
        "fields": VNDB_FIELDS,
        "results": limit,
    }
    data = _http_json(
        VNDB_API_URL,
        method="POST",
        payload=payload,
        headers={"User-Agent": USER_AGENT_VNDB, "Accept": "application/json"},
        timeout=15,
    )
    results = data.get("results") or []
    return [_parse_vndb_result(r) for r in results if isinstance(r, dict)]


def search_bangumi(query: str, limit: int = 8) -> List[Dict[str, Any]]:
    """Query Bangumi API v0 for Game subjects (type=4) matching query."""
    q = (query or "").strip()
    if not q:
        return []
    url = f"{BGM_SEARCH_URL}?limit={int(limit)}"
    payload = {
        "keyword": q,
        "filter": {"type": [4]},
    }
    data = _http_json(
        url,
        method="POST",
        payload=payload,
        headers={"User-Agent": USER_AGENT_BGM, "Accept": "application/json"},
        timeout=15,
    )
    results = data.get("data") or []
    return [_parse_bangumi_result(r) for r in results if isinstance(r, dict)]


def search_candidates(query: str) -> List[Dict[str, Any]]:
    """
    Query both VNDB and Bangumi in parallel and return a unified list of
    candidate dicts for interactive selection.
    """
    q = (query or "").strip()
    if not q:
        return []

    vndb_res: List[Dict[str, Any]] = []
    bgm_res: List[Dict[str, Any]] = []

    def _run_vndb() -> None:
        nonlocal vndb_res
        try:
            vndb_res = search_vndb(q, limit=8)
        except Exception:
            vndb_res = []

    def _run_bgm() -> None:
        nonlocal bgm_res
        try:
            bgm_res = search_bangumi(q, limit=8)
        except Exception:
            bgm_res = []

    t1 = threading.Thread(target=_run_vndb, daemon=True)
    t2 = threading.Thread(target=_run_bgm, daemon=True)
    t1.start()
    t2.start()
    t1.join(timeout=18)
    t2.join(timeout=18)

    return vndb_res + bgm_res


def _norm_compare(s: str) -> str:
    return re.sub(r"[\s\-_～〜・･:：!！?？。、「」『』（）()]+", "", (s or "").lower())


def _pick_best_candidate(
    candidates: List[Dict[str, Any]], query: str, item: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    if not candidates:
        return None
    ref_strings = [
        _norm_compare(x)
        for x in (query, item.get("title_jp", ""), item.get("title_cn", ""), item.get("romaji_key", ""))
        if x
    ]
    best = candidates[0]
    best_score = -1.0
    for idx, c in enumerate(candidates):
        score = max(0.0, 20.0 - idx * 2.0)  # preserve API relevance bias
        cand_titles = [
            _norm_compare(x)
            for x in (c.get("title_jp", ""), c.get("title_cn", ""), c.get("title", ""))
            if x
        ]
        for r in ref_strings:
            for ct in cand_titles:
                if r == ct:
                    score += 100.0
                elif len(r) >= 3 and (r in ct or ct in r):
                    score += 35.0
        # Slight boost for matching release year
        item_rel = (item.get("released") or "")[:4]
        cand_rel = (c.get("released") or "")[:4]
        if item_rel and cand_rel and item_rel == cand_rel:
            score += 25.0
        if c.get("cover_remote_url"):
            score += 5.0
        if score > best_score:
            best_score = score
            best = c
    return best


def download_cover(item_id: int, remote_url: str) -> str:
    """
    Download a remote cover image to COVERS_DIR/<item_id>.jpg atomically.
    Returns the served cover_url string or '' on failure.
    """
    if not remote_url:
        return ""
    os.makedirs(db.COVERS_DIR, exist_ok=True)
    dst = os.path.join(db.COVERS_DIR, f"{item_id}.jpg")
    tmp = f"{dst}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        headers = {
            "User-Agent": USER_AGENT_BGM,
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        }
        if "bgm.tv" in remote_url or "lain.bgm.tv" in remote_url:
            headers["Referer"] = "https://bgm.tv/"
        req = urllib.request.Request(remote_url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read()
        if not data or len(data) < 256:
            return ""
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dst)
        return f"/covers/{item_id}.jpg?t={int(time.time())}"
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return ""


def _has_chinese_prose(text: str) -> bool:
    if not text:
        return False
    cjk = len(_CJK_RE.findall(text))
    kana = len(_KANA_RE.findall(text))
    return cjk >= 12 and kana < cjk * 0.25


def apply_candidate(item_id: int, candidate: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Apply a user-selected candidate dict (from VNDB or Bangumi) to an item."""
    item = db.get_item(item_id)
    if not item:
        return None

    source = str(candidate.get("source") or "").lower()
    ext_id = str(candidate.get("ext_id") or "")
    updates: Dict[str, Any] = {}

    if source == "vndb":
        if ext_id:
            updates["vndb_id"] = ext_id
        if candidate.get("title"):
            updates["title_en"] = candidate["title"]
        if candidate.get("title_jp"):
            updates["title_jp"] = candidate["title_jp"]
        if candidate.get("title_cn"):
            updates["title_cn"] = candidate["title_cn"]
        if candidate.get("developer"):
            updates["developer"] = candidate["developer"]
        if candidate.get("released"):
            updates["released"] = candidate["released"]
        if candidate.get("rating"):
            updates["rating"] = candidate["rating"]
        if candidate.get("votecount"):
            updates["votecount"] = candidate["votecount"]
        if candidate.get("description"):
            updates["description"] = candidate["description"]
        if candidate.get("tags"):
            updates["tags"] = candidate["tags"]
        if "is_nsfw_cover" in candidate:
            updates["is_nsfw_cover"] = candidate["is_nsfw_cover"]
    else:
        if ext_id:
            updates["bgm_id"] = ext_id
        if candidate.get("title_cn"):
            updates["title_cn"] = candidate["title_cn"]
        if candidate.get("title_jp"):
            updates["title_jp"] = candidate["title_jp"]
        if candidate.get("developer"):
            updates["developer"] = candidate["developer"]
        if candidate.get("released"):
            updates["released"] = candidate["released"]
        if candidate.get("rating"):
            updates["rating"] = candidate["rating"]
        if candidate.get("votecount"):
            updates["votecount"] = candidate["votecount"]
        if candidate.get("description"):
            updates["description"] = candidate["description"]
        if candidate.get("tags"):
            updates["tags"] = candidate["tags"]

    cover_remote = str(candidate.get("cover_remote_url") or "")
    if cover_remote:
        local_cover = download_cover(item_id, cover_remote)
        if local_cover:
            updates["cover_url"] = local_cover

    return db.update_item(item_id, updates)


def _build_queries(item: Dict[str, Any]) -> List[str]:
    candidates: List[str] = []
    for raw in (item.get("title_jp", ""), item.get("title_cn", ""), item.get("title_en", ""), item.get("romaji_key", "")):
        cleaned = clean_search_query(raw)
        if cleaned and cleaned not in candidates:
            candidates.append(cleaned)
        base = _base_title_query(cleaned)
        if base and base not in candidates:
            candidates.append(base)
    return candidates


def scrape_item(item_id: int) -> Dict[str, Any]:
    """
    Smart auto-scrape for a single item:
    1. Searches VNDB API v2 using prioritized cleaned queries.
    2. Enriches Chinese title_cn & Chinese description via Bangumi API v0 when needed.
    3. Falls back to Bangumi as primary if VNDB has no match.
    4. Downloads cover image into COVERS_DIR/<item_id>.jpg.
    """
    item = db.get_item(item_id)
    if not item:
        return {"ok": False, "matched": False, "item": None, "error": "Item not found"}

    queries = _build_queries(item)
    if not queries:
        return {"ok": True, "matched": False, "item": item, "error": "No searchable title"}

    vndb_match: Optional[Dict[str, Any]] = None
    bgm_match: Optional[Dict[str, Any]] = None
    last_error = ""

    # Step 1: Query VNDB
    for q in queries[:4]:
        try:
            res = search_vndb(q, limit=8)
            if res:
                vndb_match = _pick_best_candidate(res, q, item)
                break
        except Exception as exc:
            last_error = f"VNDB error: {exc}"

    # Step 2: Query Bangumi if no VNDB match OR need Chinese title_cn / description
    need_bgm = (
        vndb_match is None
        or not (item.get("title_cn") or vndb_match.get("title_cn"))
        or not _has_chinese_prose(vndb_match.get("description") or "")
    )
    if need_bgm:
        bgm_queries: List[str] = []
        if vndb_match and vndb_match.get("title_jp"):
            bgm_queries.append(vndb_match["title_jp"])
        for q in queries[:3]:
            if q not in bgm_queries:
                bgm_queries.append(q)
        for q in bgm_queries[:3]:
            try:
                res = search_bangumi(q, limit=6)
                if res:
                    bgm_match = _pick_best_candidate(res, q, item)
                    break
            except Exception as exc:
                if not last_error:
                    last_error = f"Bangumi error: {exc}"

    if not vndb_match and not bgm_match:
        out: Dict[str, Any] = {"ok": True, "matched": False, "item": item}
        if last_error:
            out["error"] = last_error
        return out

    updates: Dict[str, Any] = {}
    cover_remote = ""

    if vndb_match:
        updates["vndb_id"] = vndb_match["ext_id"]
        if vndb_match["title"]:
            updates["title_en"] = vndb_match["title"]
        if vndb_match["title_jp"]:
            updates["title_jp"] = vndb_match["title_jp"]
        if vndb_match["title_cn"] and not item.get("title_cn"):
            updates["title_cn"] = vndb_match["title_cn"]
        if vndb_match["developer"]:
            updates["developer"] = vndb_match["developer"]
        if vndb_match["released"]:
            updates["released"] = vndb_match["released"]
        if vndb_match["rating"]:
            updates["rating"] = vndb_match["rating"]
        if vndb_match["votecount"]:
            updates["votecount"] = vndb_match["votecount"]
        if vndb_match["description"]:
            updates["description"] = vndb_match["description"]
        if vndb_match["tags"]:
            updates["tags"] = vndb_match["tags"]
        updates["is_nsfw_cover"] = vndb_match["is_nsfw_cover"]
        cover_remote = vndb_match["cover_remote_url"]

    if bgm_match:
        updates["bgm_id"] = bgm_match["ext_id"]
        # Fill Chinese title if missing
        if bgm_match["title_cn"] and not (item.get("title_cn") or updates.get("title_cn")):
            updates["title_cn"] = bgm_match["title_cn"]
        if bgm_match["title_jp"] and not (item.get("title_jp") or updates.get("title_jp")):
            updates["title_jp"] = bgm_match["title_jp"]
        if bgm_match["developer"] and not (item.get("developer") or updates.get("developer")):
            updates["developer"] = bgm_match["developer"]
        if bgm_match["released"] and not (item.get("released") or updates.get("released")):
            updates["released"] = bgm_match["released"]
        if not updates.get("rating") and bgm_match["rating"]:
            updates["rating"] = bgm_match["rating"]
        if not updates.get("votecount") and bgm_match["votecount"]:
            updates["votecount"] = bgm_match["votecount"]
        # Prefer Chinese description from Bangumi over English VNDB description
        if bgm_match["description"] and (
            not updates.get("description") or not _has_chinese_prose(updates["description"])
        ):
            updates["description"] = bgm_match["description"]
        if not updates.get("tags") and bgm_match["tags"]:
            updates["tags"] = bgm_match["tags"]
        if not cover_remote and bgm_match["cover_remote_url"]:
            cover_remote = bgm_match["cover_remote_url"]

    if cover_remote:
        local_cover = download_cover(item_id, cover_remote)
        if local_cover:
            updates["cover_url"] = local_cover
        elif bgm_match and bgm_match["cover_remote_url"] and bgm_match["cover_remote_url"] != cover_remote:
            local_cover = download_cover(item_id, bgm_match["cover_remote_url"])
            if local_cover:
                updates["cover_url"] = local_cover

    updated = db.update_item(item_id, updates) or item
    return {"ok": True, "matched": True, "item": updated}


def get_batch_status() -> Dict[str, Any]:
    with _BATCH_LOCK:
        return dict(_BATCH_STATUS)


def stop_batch_scrape() -> Dict[str, Any]:
    _BATCH_STOP_EVENT.set()
    return {"ok": True}


def start_batch_scrape(
    only_unscraped: bool = True, include_tgz: bool = True
) -> Dict[str, Any]:
    """Start the singleton background batch scraping worker thread."""
    global _BATCH_THREAD
    with _BATCH_LOCK:
        if _BATCH_STATUS["running"]:
            return {"ok": True, "started": False, "status": dict(_BATCH_STATUS)}

        all_items = db.get_all_items()
        queue: List[Dict[str, Any]] = []
        for it in all_items:
            if it["item_type"] == "tool":
                continue
            if not include_tgz and it["item_type"] == "tgz_subitem":
                continue
            if only_unscraped and (it["cover_url"] or it["vndb_id"] or it["bgm_id"]):
                continue
            queue.append(it)

        _BATCH_STOP_EVENT.clear()
        _BATCH_STATUS.update(
            {
                "running": True,
                "done": 0,
                "total": len(queue),
                "current_title": "",
                "succeeded": 0,
                "failed": 0,
            }
        )

        def _worker() -> None:
            try:
                for idx, it in enumerate(queue):
                    if _BATCH_STOP_EVENT.is_set():
                        break
                    title = it["title_cn"] or it["title_jp"] or it["romaji_key"]
                    with _BATCH_LOCK:
                        _BATCH_STATUS["current_title"] = title
                    try:
                        res = scrape_item(it["id"])
                        ok = bool(res.get("matched"))
                    except Exception:
                        ok = False
                    with _BATCH_LOCK:
                        _BATCH_STATUS["done"] += 1
                        if ok:
                            _BATCH_STATUS["succeeded"] += 1
                        else:
                            _BATCH_STATUS["failed"] += 1
                    if idx + 1 < len(queue):
                        if _BATCH_STOP_EVENT.wait(1.2):
                            break
            finally:
                with _BATCH_LOCK:
                    _BATCH_STATUS["running"] = False
                    _BATCH_STATUS["current_title"] = ""

        _BATCH_THREAD = threading.Thread(target=_worker, name="galvault-batch-scraper", daemon=True)
        _BATCH_THREAD.start()
        return {"ok": True, "started": True, "status": dict(_BATCH_STATUS)}
