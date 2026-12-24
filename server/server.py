"""
GalVault Web Server (100% Python 3.10+ Standard Library ONLY).

Runs on TrueNAS SCALE / Community Edition (python:3.12-slim), standard Docker,
or directly on Windows/Linux Python 3.10+ with zero third-party pip dependencies.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import signal
import sys
import threading
import time
import urllib.parse
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional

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
            "Content-Type, Authorization, X-Requested-With",
        )
        self.send_header("Access-Control-Max-Age", "86400")

    def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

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
            if path == "/api/stats":
                self._send_json(db.get_stats())
                return

            if path == "/api/items":
                items, total = db.query_items(params)
                self._send_json({"items": items, "total": total})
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
