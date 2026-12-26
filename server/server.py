"""
GalVault Web Server (100% Python 3.10+ Standard Library ONLY).

Runs on TrueNAS SCALE / Community Edition (python:3.12-slim), standard Docker,
or directly on Windows/Linux Python 3.10+ with zero third-party pip dependencies.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import signal
import sys
import threading
import time
import urllib.parse
import uuid
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple

# Ensure sibling modules import cleanly regardless of working directory
SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

import db
import scanner
import scraper

STATIC_DIR = os.path.join(SERVER_DIR, "static")

# Ensure common modern MIME types are registered
mimetypes.add_type("application/javascript; charset=utf-8", ".js")
mimetypes.add_type("text/css; charset=utf-8", ".css")
mimetypes.add_type("text/html; charset=utf-8", ".html")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("image/svg+xml", ".svg")

_ITEM_ID_RE = re.compile(r"^/api/items/(\d+)$")
_ITEM_SCRAPE_RE = re.compile(r"^/api/items/(\d+)/scrape$")
_ITEM_APPLY_RE = re.compile(r"^/api/items/(\d+)/apply_candidate$")
_ITEM_SAVES_RE = re.compile(r"^/api/items/(\d+)/saves$")
_ITEM_SUBITEMS_RE = re.compile(r"^/api/items/(\d+)/subitems$")

# Optional Access PIN & Session state (100% stdlib)
_AUTH_LOCK = threading.Lock()
_SESSIONS: Dict[str, float] = {}
_AUTH_FAILURES: Dict[str, List[float]] = {}
_PIN_ITERATIONS = 120_000
_SESSION_TTL = 30 * 86400  # 30 days
_RATE_LIMIT_MAX_FAILS = 8
_RATE_LIMIT_WINDOW_S = 60.0

_PUBLIC_STATIC_PATHS = {
    "",
    "/",
    "/index.html",
    "/style.css",
    "/app.js",
    "/favicon.ico",
}
_AGENT_ALLOWED_PATHS = {
    "/api/local/sync",
    "/api/playtime/record",
    "/api/archive/complete",
    "/api/saves/notify",
}


def _hash_pin(pin: str, salt_hex: str) -> str:
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        pin.encode("utf-8"),
        bytes.fromhex(salt_hex),
        _PIN_ITERATIONS,
    )
    return dk.hex()


def _is_pin_enabled() -> bool:
    pin_salt = db.get_meta("pin_salt").strip()
    pin_hash = db.get_meta("pin_hash").strip()
    if pin_salt and pin_hash:
        return True
    env_pin = os.environ.get("GAL_PIN", "").strip()
    if env_pin and db.get_meta("pin_disabled") != "1":
        return True
    return False


def _verify_pin(pin: str) -> bool:
    if not pin:
        return False
    pin_salt = db.get_meta("pin_salt").strip()
    pin_hash = db.get_meta("pin_hash").strip()
    if pin_salt and pin_hash:
        try:
            computed = _hash_pin(pin, pin_salt)
            return hmac.compare_digest(computed, pin_hash)
        except Exception:
            return False
    env_pin = os.environ.get("GAL_PIN", "").strip()
    if env_pin and db.get_meta("pin_disabled") != "1":
        return hmac.compare_digest(pin, env_pin)
    return False


def _create_session() -> str:
    now = time.time()
    tok = secrets.token_urlsafe(32)
    with _AUTH_LOCK:
        # Opportunistically prune expired sessions
        expired = [k for k, exp in _SESSIONS.items() if exp <= now]
        for k in expired:
            _SESSIONS.pop(k, None)
        _SESSIONS[tok] = now + _SESSION_TTL
    return tok


def _clear_all_sessions() -> None:
    with _AUTH_LOCK:
        _SESSIONS.clear()


def _extract_session_token(handler: BaseHTTPRequestHandler) -> str:
    tok = (handler.headers.get("X-GalVault-Token") or "").strip()
    if tok:
        return tok
    auth_hdr = (handler.headers.get("Authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        tok = auth_hdr[7:].strip()
        if tok:
            return tok
    cookie_hdr = handler.headers.get("Cookie") or ""
    if cookie_hdr:
        try:
            jar = SimpleCookie()
            jar.load(cookie_hdr)
            morsel = jar.get("galvault_session")
            if morsel and morsel.value:
                return morsel.value.strip()
        except Exception:
            pass
    return ""


def _is_authenticated(handler: BaseHTTPRequestHandler) -> bool:
    tok = _extract_session_token(handler)
    if not tok:
        return False
    now = time.time()
    with _AUTH_LOCK:
        exp = _SESSIONS.get(tok)
        if exp is None:
            return False
        if exp <= now:
            _SESSIONS.pop(tok, None)
            return False
        return True


def _is_trusted_agent(handler: BaseHTTPRequestHandler) -> bool:
    configured = (db.get_meta("agent_token") or os.environ.get("GAL_AGENT_TOKEN", "")).strip()
    if not configured:
        return True
    req_tok = (handler.headers.get("X-Agent-Token") or "").strip()
    return bool(req_tok) and hmac.compare_digest(req_tok, configured)


def _is_agent_route(path: str) -> bool:
    return path.startswith("/api/agent_bridge/") or path in _AGENT_ALLOWED_PATHS


def _is_rate_limited(client_ip: str) -> bool:
    now = time.time()
    cutoff = now - _RATE_LIMIT_WINDOW_S
    with _AUTH_LOCK:
        recent = [ts for ts in _AUTH_FAILURES.get(client_ip, []) if ts > cutoff]
        if recent:
            _AUTH_FAILURES[client_ip] = recent
        else:
            _AUTH_FAILURES.pop(client_ip, None)
        return len(recent) >= _RATE_LIMIT_MAX_FAILS


def _record_auth_failure(client_ip: str) -> None:
    now = time.time()
    cutoff = now - _RATE_LIMIT_WINDOW_S
    with _AUTH_LOCK:
        recent = [ts for ts in _AUTH_FAILURES.get(client_ip, []) if ts > cutoff]
        recent.append(now)
        _AUTH_FAILURES[client_ip] = recent


def _clear_auth_failures(client_ip: str) -> None:
    with _AUTH_LOCK:
        _AUTH_FAILURES.pop(client_ip, None)


def _session_cookie_header(token: str, max_age: int = _SESSION_TTL) -> Tuple[str, str]:
    return (
        "Set-Cookie",
        f"galvault_session={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age={max_age}",
    )


class _AgentRelay:
    """
    PNA-proof Long-Poll Agent Relay Bridge.
    Allows browsers visiting http://<YOUR_NAS_IP>:8899 (where Chromium blocks
    non-HTTPS Private Network Access to http://127.0.0.1:18765) as well as
    phones/tablets on LAN to control the Windows Local Agent seamlessly.
    """

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._last_seen: float = 0.0
        self._ping_info: Dict[str, Any] = {}
        self._tasks: list = []
        self._cmd_queue: list = []
        self._results: Dict[str, tuple[int, Dict[str, Any]]] = {}

    def poll(self, payload: Dict[str, Any], wait_s: float = 10.0) -> list:
        now = time.time()
        with self._cond:
            self._last_seen = now
            if isinstance(payload.get("ping"), dict):
                self._ping_info = payload["ping"]
            if isinstance(payload.get("tasks"), list):
                self._tasks = payload["tasks"]
            if not self._cmd_queue and wait_s > 0:
                self._cond.wait(timeout=wait_s)
            self._last_seen = time.time()
            cmds = list(self._cmd_queue)
            self._cmd_queue.clear()
            return cmds

    def post_result(self, cmd_id: str, status_code: int, data: Dict[str, Any]) -> None:
        with self._cond:
            self._last_seen = time.time()
            self._results[cmd_id] = (status_code, data)
            self._cond.notify_all()

    def is_online(self) -> bool:
        with self._cond:
            return (time.time() - self._last_seen) < 25.0 and bool(self._ping_info)

    def get_ping(self) -> Optional[Dict[str, Any]]:
        with self._cond:
            if (time.time() - self._last_seen) < 25.0 and self._ping_info:
                return dict(self._ping_info, relayed=True)
            return None

    def get_tasks(self) -> list:
        with self._cond:
            return list(self._tasks)

    def dispatch(self, path: str, body: Dict[str, Any], timeout_s: float = 15.0) -> tuple[int, Dict[str, Any]]:
        cmd_id = uuid.uuid4().hex
        deadline = time.time() + timeout_s
        with self._cond:
            if (time.time() - self._last_seen) >= 25.0:
                return int(HTTPStatus.SERVICE_UNAVAILABLE), {"ok": False, "error": "本机助手未在线"}
            self._cmd_queue.append({"cmd_id": cmd_id, "path": path, "body": body})
            self._cond.notify_all()
            while cmd_id not in self._results:
                rem = deadline - time.time()
                if rem <= 0:
                    return int(HTTPStatus.GATEWAY_TIMEOUT), {"ok": False, "error": "等待本机助手响应超时"}
                self._cond.wait(timeout=rem)
            return self._results.pop(cmd_id)


AGENT_RELAY = _AgentRelay()


class GalVaultHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30

    def log_message(self, format: str, *args: Any) -> None:
        # Concise request logging to stdout (docker logs friendly)
        sys.stdout.write(f"[GalVault] {self.address_string()} - {format % args}\n")
        sys.stdout.flush()

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header(
            "Access-Control-Allow-Methods", "GET, POST, PATCH, PUT, DELETE, OPTIONS"
        )
        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type, Authorization, X-Requested-With, X-GalVault-Token, X-Agent-Token",
        )
        self.send_header("Access-Control-Max-Age", "86400")

    def _send_json(
        self,
        data: Any,
        status: int = HTTPStatus.OK,
        extra_headers: Optional[List[Tuple[str, str]]] = None,
    ) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_cors_headers()
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _check_auth_gate(self, path: str) -> bool:
        if not _is_pin_enabled():
            return True
        if _is_authenticated(self):
            return True
        if path in _PUBLIC_STATIC_PATHS or path.startswith("/static/"):
            return True
        if path in ("/api/auth/status", "/api/auth/unlock", "/api/auth/logout", "/api/auth/set_pin"):
            return True
        if _is_agent_route(path) and _is_trusted_agent(self):
            return True
        self.close_connection = True
        self._send_json(
            {"ok": False, "auth_required": True, "error": "访问已锁定，请输入访问口令"},
            status=HTTPStatus.UNAUTHORIZED,
            extra_headers=[("Connection", "close")],
        )
        return False

    def _read_json_body(self) -> Optional[Dict[str, Any]]:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > 20 * 1024 * 1024:
            self._send_json({"ok": False, "error": "Payload too large"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return None
        raw = self.rfile.read(length)
        if not raw:
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
            if not isinstance(parsed, dict):
                self._send_json({"ok": False, "error": "JSON body must be an object"}, HTTPStatus.BAD_REQUEST)
                return None
            return parsed
        except Exception as exc:
            self._send_json({"ok": False, "error": f"Invalid JSON: {exc}"}, HTTPStatus.BAD_REQUEST)
            return None

    def _serve_file(
        self, base_dir: str, rel_path: str, cache_control: str = "no-cache"
    ) -> None:
        clean_rel = urllib.parse.unquote(rel_path).lstrip("/")
        if not clean_rel or ".." in clean_rel.replace("\\", "/").split("/"):
            self._send_json({"ok": False, "error": "Invalid path"}, HTTPStatus.BAD_REQUEST)
            return

        abs_base = os.path.abspath(base_dir)
        target = os.path.abspath(os.path.join(abs_base, clean_rel))
        if not (target == abs_base or target.startswith(abs_base + os.sep)):
            self._send_json({"ok": False, "error": "Forbidden"}, HTTPStatus.FORBIDDEN)
            return

        if not os.path.isfile(target):
            self._send_json({"ok": False, "error": "Not found"}, HTTPStatus.NOT_FOUND)
            return

        ctype, _ = mimetypes.guess_type(target)
        if not ctype:
            ctype = "application/octet-stream"
        if ctype.startswith("text/") and "charset=" not in ctype:
            ctype += "; charset=utf-8"

        try:
            with open(target, "rb") as f:
                data = f.read()
        except OSError:
            self._send_json({"ok": False, "error": "Failed to read file"}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        self.send_response(HTTPStatus.OK)
        self._send_cors_headers()
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache_control)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        params = {k: v[0] for k, v in qs.items() if v}

        try:
            if not self._check_auth_gate(path):
                return

            if path == "/api/auth/status":
                pin_enabled = _is_pin_enabled()
                is_auth = _is_authenticated(self)
                self._send_json(
                    {
                        "ok": True,
                        "pin_enabled": pin_enabled,
                        "authenticated": (not pin_enabled) or is_auth,
                    }
                )
                return

            if path == "/api/stats":
                self._send_json(db.get_stats())
                return

            if path == "/api/duplicates":
                self._send_json(db.get_duplicates_report())
                return

            if path == "/api/items":
                items, total = db.query_items(params)
                self._send_json({"items": items, "total": total})
                return

            m_saves = _ITEM_SAVES_RE.match(path)
            if m_saves:
                res = db.list_item_saves(int(m_saves.group(1)))
                if not res:
                    self._send_json({"ok": False, "error": "Item not found"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(res)
                return

            m_subitems = _ITEM_SUBITEMS_RE.match(path)
            if m_subitems:
                item_id = int(m_subitems.group(1))
                item = db.get_item(item_id)
                if not item:
                    self._send_json({"ok": False, "error": "Item not found"}, HTTPStatus.NOT_FOUND)
                    return
                refresh = params.get("refresh", "") == "1"
                if item.get("archive_subitems") and not refresh:
                    self._send_json(
                        {"ok": True, "subitems": item["archive_subitems"], "cached": True}
                    )
                    return

                nas_rel = (item.get("nas_rel_path") or "").replace("\\", "/").strip("/")
                if nas_rel.lower().endswith((".zip", ".tar", ".tgz", ".tar.gz")):
                    full_path = os.path.join(db.GAL_ROOT, *nas_rel.split("/"))
                    if os.path.isfile(full_path):
                        subitems = scanner.inspect_archive_subitems(full_path)
                        if subitems is not None:
                            db.update_item(item_id, {"archive_subitems": subitems})
                            self._send_json(
                                {"ok": True, "subitems": subitems, "cached": False}
                            )
                            return

                if AGENT_RELAY.is_online():
                    st_code, res_data = AGENT_RELAY.dispatch(
                        "/api/list_archive",
                        {
                            "nas_rel_path": item.get("nas_rel_path") or "",
                            "local_rel_path": item.get("local_rel_path") or "",
                            "password": item.get("password") or "",
                        },
                        timeout_s=25.0,
                    )
                    if (
                        st_code == int(HTTPStatus.OK)
                        and res_data.get("ok")
                        and isinstance(res_data.get("subitems"), list)
                    ):
                        subitems = res_data["subitems"]
                        db.update_item(item_id, {"archive_subitems": subitems})
                        self._send_json(
                            {"ok": True, "subitems": subitems, "cached": False}
                        )
                        return
                    self._send_json(
                        {
                            "ok": True,
                            "subitems": item.get("archive_subitems") or [],
                            "cached": False,
                            "needs_agent": False,
                            "agent_error": res_data.get("error", ""),
                        }
                    )
                    return

                self._send_json(
                    {
                        "ok": True,
                        "subitems": item.get("archive_subitems") or [],
                        "cached": False,
                        "needs_agent": True,
                    }
                )
                return

            m_item = _ITEM_ID_RE.match(path)
            if m_item:
                item = db.get_item(int(m_item.group(1)))
                if not item:
                    self._send_json({"ok": False, "error": "Item not found"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(item)
                return

            if path == "/api/scrape/candidates":
                q = params.get("q", "").strip()
                candidates = scraper.search_candidates(q) if q else []
                self._send_json({"candidates": candidates})
                return

            if path == "/api/scrape/status":
                self._send_json(scraper.get_batch_status())
                return

            if path == "/api/agent_relay/api/ping":
                info = AGENT_RELAY.get_ping()
                if not info:
                    self._send_json({"ok": False, "error": "本机助手未在线"}, HTTPStatus.SERVICE_UNAVAILABLE)
                else:
                    self._send_json(info)
                return

            if path == "/api/agent_relay/api/tasks":
                self._send_json({"tasks": AGENT_RELAY.get_tasks()})
                return

            if path.startswith("/covers/"):
                filename = path[len("/covers/"):]
                self._serve_file(db.COVERS_DIR, filename, cache_control="public, max-age=86400")
                return

            if path == "/" or path == "":
                self._serve_file(STATIC_DIR, "index.html", cache_control="no-cache")
                return

            if path.startswith("/static/"):
                self._serve_file(STATIC_DIR, path[len("/static/"):], cache_control="no-cache")
                return

            if not path.startswith("/api/"):
                self._serve_file(STATIC_DIR, path.lstrip("/"), cache_control="no-cache")
                return

            self._send_json({"ok": False, "error": "Endpoint not found"}, HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_PATCH(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        try:
            if not self._check_auth_gate(path):
                return
            m_item = _ITEM_ID_RE.match(path)
            if not m_item:
                self._send_json({"ok": False, "error": "Endpoint not found"}, HTTPStatus.NOT_FOUND)
                return
            body = self._read_json_body()
            if body is None:
                return
            item = db.update_item(int(m_item.group(1)), body)
            if not item:
                self._send_json({"ok": False, "error": "Item not found"}, HTTPStatus.NOT_FOUND)
                return
            self._send_json({"ok": True, "item": item})
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path

        try:
            if not self._check_auth_gate(path):
                return

            if path == "/api/auth/unlock":
                body = self._read_json_body()
                if body is None:
                    return
                client_ip = self.client_address[0] if self.client_address else "unknown"
                if _is_rate_limited(client_ip):
                    self._send_json(
                        {"ok": False, "error": "尝试次数过多，请 60 秒后再试"},
                        status=HTTPStatus.TOO_MANY_REQUESTS,
                    )
                    return
                pin = str(body.get("pin") or "")
                if _is_pin_enabled() and not _verify_pin(pin):
                    _record_auth_failure(client_ip)
                    self._send_json(
                        {"ok": False, "auth_required": True, "error": "访问口令错误"},
                        status=HTTPStatus.UNAUTHORIZED,
                    )
                    return
                _clear_auth_failures(client_ip)
                tok = _create_session()
                self._send_json(
                    {"ok": True, "token": tok},
                    extra_headers=[_session_cookie_header(tok)],
                )
                return

            if path == "/api/auth/logout":
                tok = _extract_session_token(self)
                if tok:
                    with _AUTH_LOCK:
                        _SESSIONS.pop(tok, None)
                self._send_json(
                    {"ok": True},
                    extra_headers=[_session_cookie_header("", max_age=0)],
                )
                return

            if path == "/api/auth/set_pin":
                body = self._read_json_body()
                if body is None:
                    return
                client_ip = self.client_address[0] if self.client_address else "unknown"
                pin_enabled = _is_pin_enabled()
                is_auth = _is_authenticated(self)
                current_pin = str(body.get("current_pin") or "")
                new_pin = str(body.get("new_pin") or "")

                if pin_enabled and not is_auth:
                    if _is_rate_limited(client_ip):
                        self._send_json(
                            {"ok": False, "error": "尝试次数过多，请 60 秒后再试"},
                            status=HTTPStatus.TOO_MANY_REQUESTS,
                        )
                        return
                    if not _verify_pin(current_pin):
                        _record_auth_failure(client_ip)
                        self._send_json(
                            {"ok": False, "auth_required": True, "error": "当前口令错误"},
                            status=HTTPStatus.UNAUTHORIZED,
                        )
                        return

                if new_pin == "":
                    db.set_meta("pin_salt", "")
                    db.set_meta("pin_hash", "")
                    db.set_meta("pin_disabled", "1")
                    _clear_all_sessions()
                    _clear_auth_failures(client_ip)
                    self._send_json(
                        {"ok": True, "pin_enabled": False, "token": ""},
                        extra_headers=[_session_cookie_header("", max_age=0)],
                    )
                    return

                if not (4 <= len(new_pin) <= 32):
                    self._send_json(
                        {"ok": False, "error": "口令长度需在 4 到 32 个字符之间"},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return

                salt_hex = secrets.token_hex(16)
                hash_hex = _hash_pin(new_pin, salt_hex)
                db.set_meta("pin_salt", salt_hex)
                db.set_meta("pin_hash", hash_hex)
                db.set_meta("pin_disabled", "0")
                _clear_all_sessions()
                _clear_auth_failures(client_ip)
                tok = _create_session()
                self._send_json(
                    {"ok": True, "pin_enabled": True, "token": tok},
                    extra_headers=[_session_cookie_header(tok)],
                )
                return

            if path == "/api/admin/reload":
                self._send_json({"ok": True, "reloading": True})

                def _do_reload() -> None:
                    try:
                        scraper.stop_batch_scrape()
                    except Exception:
                        pass
                    try:
                        db.close_db()
                    except Exception:
                        pass
                    os.execv(
                        sys.executable,
                        [sys.executable, "-u", os.path.abspath(__file__)],
                    )

                timer = threading.Timer(0.25, _do_reload)
                timer.daemon = True
                timer.start()
                return

            if path == "/api/archive/complete":
                body = self._read_json_body()
                if body is None:
                    return
                updated = db.complete_archive_to_nas(body)
                if not updated:
                    self._send_json({"ok": False, "error": "Item not found"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json({"ok": True, "item": updated, "stats": db.get_stats()})
                return

            if path == "/api/playtime/record":
                body = self._read_json_body()
                if body is None:
                    return
                updated = db.record_playtime(
                    item_id=body.get("item_id"),
                    local_rel_path=str(body.get("local_rel_path") or ""),
                    romaji_key=str(body.get("romaji_key") or ""),
                    added_minutes=body.get("added_minutes", 0),
                    played_at=body.get("played_at"),
                )
                if not updated:
                    self._send_json({"ok": False, "error": "Item not found"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json({"ok": True, "item": updated})
                return

            if path == "/api/saves/notify":
                body = self._read_json_body()
                if body is None:
                    return
                res = db.notify_item_saves(
                    item_id=body.get("item_id"),
                    local_rel_path=str(body.get("local_rel_path") or ""),
                    romaji_key=str(body.get("romaji_key") or ""),
                )
                if not res:
                    self._send_json({"ok": False, "error": "Item not found"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(res)
                return

            m_subitems = _ITEM_SUBITEMS_RE.match(path)
            if m_subitems:
                item_id = int(m_subitems.group(1))
                body = self._read_json_body()
                if body is None:
                    return
                subitems = body.get("subitems")
                if not isinstance(subitems, list):
                    self._send_json(
                        {"ok": False, "error": "subitems must be a list"},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                updated = db.update_item(item_id, {"archive_subitems": subitems})
                if not updated:
                    self._send_json({"ok": False, "error": "Item not found"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json({"ok": True, "item": updated})
                return

            if path == "/api/scan":
                res = scanner.scan_nas()
                self._send_json(res)
                return

            if path == "/api/local/sync":
                body = self._read_json_body()
                if body is None:
                    return
                res = scanner.sync_local_inventory(body)
                self._send_json(res)
                return

            m_scrape = _ITEM_SCRAPE_RE.match(path)
            if m_scrape:
                item_id = int(m_scrape.group(1))
                res = scraper.scrape_item(item_id)
                status = HTTPStatus.OK if res.get("item") is not None else HTTPStatus.NOT_FOUND
                self._send_json(res, status=status)
                return

            m_apply = _ITEM_APPLY_RE.match(path)
            if m_apply:
                item_id = int(m_apply.group(1))
                body = self._read_json_body()
                if body is None:
                    return
                cand = body.get("candidate") if isinstance(body.get("candidate"), dict) else body
                item = scraper.apply_candidate(item_id, cand)
                if not item:
                    self._send_json({"ok": False, "error": "Item not found"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json({"ok": True, "item": item})
                return

            if path == "/api/scrape/batch":
                body = self._read_json_body()
                if body is None:
                    return
                only_unscraped = bool(body.get("only_unscraped", True))
                include_tgz = bool(body.get("include_tgz", True))
                res = scraper.start_batch_scrape(
                    only_unscraped=only_unscraped, include_tgz=include_tgz
                )
                self._send_json(res)
                return

            if path == "/api/scrape/stop":
                self._send_json(scraper.stop_batch_scrape())
                return

            if path == "/api/agent_bridge/poll":
                body = self._read_json_body()
                if body is None:
                    return
                wait_s = min(max(float(body.get("wait_s", 10.0)), 0.0), 15.0)
                cmds = AGENT_RELAY.poll(body, wait_s=wait_s)
                self._send_json({"ok": True, "commands": cmds})
                return

            if path == "/api/agent_bridge/result":
                body = self._read_json_body()
                if body is None:
                    return
                cmd_id = str(body.get("cmd_id", ""))
                st_code = int(body.get("status", 200))
                res_data = body.get("data") if isinstance(body.get("data"), dict) else {"ok": True}
                if cmd_id:
                    AGENT_RELAY.post_result(cmd_id, st_code, res_data)
                self._send_json({"ok": True})
                return

            if path.startswith("/api/agent_relay/api/"):
                sub_path = path[len("/api/agent_relay"):]
                body = self._read_json_body()
                if body is None:
                    return
                st_code, res_data = AGENT_RELAY.dispatch(sub_path, body, timeout_s=20.0)
                self._send_json(res_data, status=st_code)
                return

            self._send_json({"ok": False, "error": "Endpoint not found"}, HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)


def create_server(host: str = "0.0.0.0", port: Optional[int] = None) -> ThreadingHTTPServer:
    listen_port = port if port is not None else int(os.environ.get("GAL_PORT", "8899"))
    db.init_db()
    auto_scan = os.environ.get("AUTO_SCAN_ON_BOOT", "0").strip().lower() in ("1", "true", "yes")
    if db.count_items() == 0 or auto_scan:
        print(f"[GalVault] Running initial NAS scan on {db.GAL_ROOT} ...", flush=True)
        try:
            res = scanner.scan_nas()
            print(
                f"[GalVault] Initial scan done: scanned={res.get('scanned', 0)}, "
                f"total={res.get('stats', {}).get('total', 0)}",
                flush=True,
            )
        except Exception as exc:
            print(f"[GalVault] Initial scan warning: {exc}", flush=True)

    ThreadingHTTPServer.allow_reuse_address = True
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer.request_queue_size = 128
    return ThreadingHTTPServer((host, listen_port), GalVaultHandler)


def main() -> None:
    port = int(os.environ.get("GAL_PORT", "8899"))
    httpd = create_server("0.0.0.0", port)

    def _handle_sigterm(signum: int, frame: Any) -> None:
        print("[GalVault] Shutting down...", flush=True)
        scraper.stop_batch_scrape()
        raise SystemExit(0)

    try:
        signal.signal(signal.SIGTERM, _handle_sigterm)
    except Exception:
        pass

    print(
        f"[GalVault] Server listening on http://0.0.0.0:{port}\n"
        f"  GAL_ROOT     = {db.GAL_ROOT}\n"
        f"  APP_DATA_DIR = {db.APP_DATA_DIR}\n"
        f"  COVERS_DIR   = {db.COVERS_DIR}\n"
        f"  SAVES_DIR    = {db.SAVES_DIR}\n"
        f"  STATIC_DIR   = {STATIC_DIR}",
        flush=True,
    )
    try:
        httpd.serve_forever()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        scraper.stop_batch_scrape()
        httpd.server_close()
        db.close_db()


if __name__ == "__main__":
    main()
