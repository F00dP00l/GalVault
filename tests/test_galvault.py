#!/usr/bin/env python3
"""
GalVault v1.2 Automated Stdlib Unit & Integration Test Suite.
100% Python standard library (unittest) with all-ages synthetic fixtures only.
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
import sys
import tarfile
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from typing import Any, Dict, Optional, Tuple

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_DIR = os.path.join(REPO_ROOT, "server")
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

import db  # noqa: E402
import scanner  # noqa: E402
import server  # noqa: E402


class _TempDbTestCase(unittest.TestCase):
    """Base test case providing an isolated temporary GAL_ROOT and SQLite database."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="galvault_test_")
        self.root = self._tmp.name
        self.app_data = os.path.join(self.root, "00_Manager", "app_data")
        self.covers_dir = os.path.join(self.root, "00_Manager", "covers")
        self.saves_dir = os.path.join(self.root, "00_Manager", "saves")
        self.db_path = os.path.join(self.app_data, "galvault.db")

        self._orig_paths = (
            db.GAL_ROOT,
            db.APP_DATA_DIR,
            db.COVERS_DIR,
            db.SAVES_DIR,
            db.DB_PATH,
        )
        db.close_db()
        db.GAL_ROOT = self.root
        db.APP_DATA_DIR = self.app_data
        db.COVERS_DIR = self.covers_dir
        db.SAVES_DIR = self.saves_dir
        db.DB_PATH = self.db_path
        server._clear_all_sessions()
        with server._AUTH_LOCK:
            server._AUTH_FAILURES.clear()

    def tearDown(self) -> None:
        db.close_db()
        server._clear_all_sessions()
        with server._AUTH_LOCK:
            server._AUTH_FAILURES.clear()
        (
            db.GAL_ROOT,
            db.APP_DATA_DIR,
            db.COVERS_DIR,
            db.SAVES_DIR,
            db.DB_PATH,
        ) = self._orig_paths
        self._tmp.cleanup()


class TestDatabaseLayer(_TempDbTestCase):
    def test_schema_init_and_v12_migration(self) -> None:
        """Verify fresh init and idempotent migration from a pre-v1.2 items table."""
        os.makedirs(self.app_data, exist_ok=True)
        # Create a legacy pre-v1.2 database without the 5 new columns
        conn = sqlite3.connect(self.db_path)
        conn.executescript(
            """
            CREATE TABLE items (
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
            INSERT INTO items (romaji_key, title_cn, nas_rel_path, nas_size_gb)
            VALUES ('CLANNAD', 'CLANNAD', '03_Single_Games/CLANNAD.zip', 6.8);
            """
        )
        conn.commit()
        conn.close()

        db.init_db(self.db_path)
        items = db.get_all_items()
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["romaji_key"], "CLANNAD")
        self.assertEqual(item["play_time_minutes"], 0)
        self.assertEqual(item["last_played_at"], 0.0)
        self.assertEqual(item["save_backup_at"], 0.0)
        self.assertEqual(item["save_backup_count"], 0)
        self.assertEqual(item["archive_subitems"], [])

    def test_upsert_cross_matching_and_metadata_preservation(self) -> None:
        """Verify upsert_nas_items + upsert_local_items cross-match to location='both'."""
        db.init_db(self.db_path)
        nas_count = db.upsert_nas_items(
            [
                {
                    "romaji_key": "CLANNAD_Main",
                    "title_cn": "CLANNAD",
                    "title_jp": "クラナド",
                    "item_type": "single",
                    "nas_rel_path": "03_Single_Games/CLANNAD_Main.7z",
                    "nas_size_gb": 5.4,
                    "developer": "Key",
                },
                {
                    "romaji_key": "Steins_Gate",
                    "title_cn": "命运石之门",
                    "title_jp": "シュタインズ・ゲート",
                    "item_type": "single",
                    "nas_rel_path": "02_Series/Science_Adventure/Steins_Gate.7z",
                    "nas_size_gb": 4.2,
                    "parent_pack": "Science_Adventure",
                },
            ]
        )
        self.assertEqual(nas_count, 2)

        # User edits favorite & rating before local sync
        all_before = db.get_all_items()
        clannad_id = next(it["id"] for it in all_before if it["romaji_key"] == "CLANNAD_Main")
        db.update_item(clannad_id, {"favorite": 1, "rating": 9.1, "vndb_id": "v4"})

        synced = db.upsert_local_items(
            [
                {
                    "romaji_key": "CLANNAD",
                    "local_rel_path": "CLANNAD",
                    "local_exes": ["CLANNAD.exe"],
                    "local_size_gb": 6.8,
                },
                {
                    "romaji_key": "Rewrite_Plus",
                    "local_rel_path": "Rewrite_Plus",
                    "local_exes": ["Rewrite.exe"],
                    "local_size_gb": 9.4,
                },
            ],
            local_root=r"C:\Games\VisualNovels",
        )
        self.assertEqual(synced, 2)

        clannad = db.get_item(clannad_id)
        self.assertIsNotNone(clannad)
        assert clannad is not None
        self.assertEqual(clannad["location"], "both")
        self.assertEqual(clannad["local_rel_path"], "CLANNAD")
        self.assertEqual(clannad["local_exes"], ["CLANNAD.exe"])
        self.assertEqual(clannad["favorite"], 1)
        self.assertEqual(clannad["vndb_id"], "v4")

        stats = db.get_stats()
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["both_count"], 1)
        self.assertEqual(stats["local_count"], 2)
        self.assertEqual(stats["nas_count"], 2)

    def test_record_playtime_and_complete_archive_to_nas(self) -> None:
        """Verify playtime recording and Local -> NAS cold archive metadata preservation."""
        db.init_db(self.db_path)
        db.upsert_local_items(
            [
                {
                    "romaji_key": "Steins_Gate",
                    "local_rel_path": "Steins_Gate",
                    "local_exes": ["SG.exe"],
                    "local_size_gb": 4.9,
                    "title_cn": "命运石之门",
                }
            ]
        )
        item = db.get_all_items()[0]
        item_id = item["id"]
        db.update_item(item_id, {"favorite": 1, "notes": "All routes cleared", "vndb_id": "v2002"})

        # Record playtime: unplayed -> playing
        updated = db.record_playtime(item_id=item_id, added_minutes=45, played_at=1710000000.0)
        self.assertIsNotNone(updated)
        assert updated is not None
        self.assertEqual(updated["play_time_minutes"], 45)
        self.assertEqual(updated["last_played_at"], 1710000000.0)
        self.assertEqual(updated["play_status"], "playing")

        # Mark finished and add more playtime -> stays finished
        db.update_item(item_id, {"play_status": "finished"})
        updated2 = db.record_playtime(local_rel_path="Steins_Gate", added_minutes=30)
        self.assertIsNotNone(updated2)
        assert updated2 is not None
        self.assertEqual(updated2["play_time_minutes"], 75)
        self.assertEqual(updated2["play_status"], "finished")

        # Cold archive keeping local copy first -> location='both'
        arch_both = db.complete_archive_to_nas(
            {
                "item_id": item_id,
                "local_rel_path": "Steins_Gate",
                "romaji_key": "Steins_Gate",
                "nas_rel_path": "03_Single_Games/Steins_Gate.zip",
                "nas_size_gb": 4.6,
                "deleted_local": False,
            }
        )
        self.assertIsNotNone(arch_both)
        assert arch_both is not None
        self.assertEqual(arch_both["location"], "both")
        self.assertEqual(arch_both["nas_rel_path"], "03_Single_Games/Steins_Gate.zip")
        self.assertEqual(arch_both["play_time_minutes"], 75)

        # Cold archive with local deletion -> location='nas', all metadata preserved
        arch_nas = db.complete_archive_to_nas(
            {
                "item_id": item_id,
                "local_rel_path": "Steins_Gate",
                "romaji_key": "Steins_Gate",
                "nas_rel_path": "03_Single_Games/Steins_Gate.zip",
                "nas_size_gb": 4.6,
                "deleted_local": True,
            }
        )
        self.assertIsNotNone(arch_nas)
        assert arch_nas is not None
        self.assertEqual(arch_nas["location"], "nas")
        self.assertEqual(arch_nas["local_rel_path"], "")
        self.assertEqual(arch_nas["local_exes"], [])
        self.assertEqual(arch_nas["local_size_gb"], 0.0)
        self.assertEqual(arch_nas["favorite"], 1)
        self.assertEqual(arch_nas["play_time_minutes"], 75)
        self.assertEqual(arch_nas["notes"], "All routes cleared")
        self.assertEqual(arch_nas["vndb_id"], "v2002")

    def test_duplicates_report(self) -> None:
        """Verify VNDB duplicate clustering, both-end reporting, and pack overlaps."""
        db.init_db(self.db_path)
        db.upsert_nas_items(
            [
                {
                    "romaji_key": "CLANNAD_Full_Voice",
                    "title_cn": "CLANNAD 全语音版",
                    "item_type": "single",
                    "nas_rel_path": "03_Single_Games/CLANNAD_Full_Voice.zip",
                    "nas_size_gb": 6.8,
                },
                {
                    "romaji_key": "Key_Classics_Pack_001",
                    "title_cn": "CLANNAD (合集版)",
                    "item_type": "tgz_subitem",
                    "nas_rel_path": "01_Mega_Collections/Key_Classics_Pack/001.tgz",
                    "nas_size_gb": 4.2,
                    "parent_pack": "Key_Classics_Pack",
                },
                {
                    "romaji_key": "Key_Classics_Pack",
                    "title_cn": "Key 经典合集",
                    "item_type": "collection",
                    "nas_rel_path": "01_Mega_Collections/Key_Classics_Pack",
                    "nas_size_gb": 22.0,
                },
                {
                    "romaji_key": "Key_Classics_Extra",
                    "title_cn": "Key 经典独立版",
                    "item_type": "single",
                    "nas_rel_path": "03_Single_Games/Key_Classics_Extra.zip",
                    "nas_size_gb": 3.5,
                },
                {
                    "romaji_key": "Science_Adv_Episode_01",
                    "title_cn": "科学ADV 第1话",
                    "item_type": "series",
                    "nas_rel_path": "02_Series/Science_Adv/Episode_01.zip",
                    "nas_size_gb": 2.0,
                    "parent_pack": "Science_Adv",
                },
                {
                    "romaji_key": "Science_Adv_Episode_02",
                    "title_cn": "科学ADV 第2话",
                    "item_type": "series",
                    "nas_rel_path": "02_Series/Science_Adv/Episode_02.zip",
                    "nas_size_gb": 2.1,
                    "parent_pack": "Science_Adv",
                },
            ]
        )
        # Attach VNDB IDs
        for it in db.get_all_items():
            if "CLANNAD" in it["title_cn"]:
                db.update_item(it["id"], {"vndb_id": "v4"})
            elif it["parent_pack"] == "Science_Adv":
                db.update_item(it["id"], {"vndb_id": "v9999"})

        # Add local copy of CLANNAD_Full_Voice to test 'both' reporting
        db.upsert_local_items(
            [
                {
                    "romaji_key": "CLANNAD_Full_Voice",
                    "local_rel_path": "CLANNAD_Full_Voice",
                    "local_exes": ["CLANNAD.exe"],
                    "local_size_gb": 7.1,
                }
            ]
        )

        report = db.get_duplicates_report()
        self.assertTrue(report["ok"])
        summary = report["summary"]
        self.assertEqual(summary["both_count"], 1)
        self.assertAlmostEqual(summary["local_reclaimable_gb"], 7.1, places=2)
        # Only v4 should be clustered (v9999 has distinct Episode_01 & Episode_02 in same pack)
        self.assertEqual(summary["duplicate_clusters_count"], 1)
        self.assertEqual(report["vndb_clusters"][0]["vndb_id"], "v4")
        self.assertAlmostEqual(report["vndb_clusters"][0]["reclaimable_gb"], 4.2, places=2)
        # Pack overlap detected between Key_Classics_Pack and Key_Classics_Extra
        self.assertEqual(summary["pack_overlaps_count"], 1)


class TestScannerArchives(_TempDbTestCase):
    def test_inspect_multi_game_zip_and_single_game_zip(self) -> None:
        """Verify stdlib inspect_archive_subitems on multi-game and single-game .zip files."""
        multi_zip = os.path.join(self.root, "Key_Classics_Pack.zip")
        with zipfile.ZipFile(multi_zip, "w", compression=zipfile.ZIP_STORED) as zf:
            # Shared outer directory wrapping two distinct games + an engine subdir to ignore
            zf.writestr("Key_Classics_Pack/CLANNAD/CLANNAD.exe", b"MZ" + b"\x00" * 1024)
            zf.writestr("Key_Classics_Pack/CLANNAD/data/script.bin", b"hello")
            zf.writestr("Key_Classics_Pack/Rewrite_Plus/Rewrite.exe", b"MZ" + b"\x00" * 2048)
            zf.writestr("Key_Classics_Pack/Little_Busters_PE.7z", b"7z" + b"\x00" * 512)
            zf.writestr("Key_Classics_Pack/savedata/ignore.sav", b"save")

        subitems = scanner.inspect_archive_subitems(multi_zip)
        self.assertIsNotNone(subitems)
        assert subitems is not None
        names = [s["name"] for s in subitems]
        self.assertEqual(names, ["CLANNAD", "Little_Busters_PE", "Rewrite_Plus"])
        by_name = {s["name"]: s for s in subitems}
        self.assertFalse(by_name["CLANNAD"]["is_inner_archive"])
        self.assertEqual(by_name["CLANNAD"]["sub_path"], "Key_Classics_Pack/CLANNAD")
        self.assertTrue(by_name["Little_Busters_PE"]["is_inner_archive"])
        self.assertEqual(
            by_name["Little_Busters_PE"]["sub_path"],
            "Key_Classics_Pack/Little_Busters_PE.7z",
        )

        # Single-game archive should return []
        single_zip = os.path.join(self.root, "Steins_Gate.zip")
        with zipfile.ZipFile(single_zip, "w") as zf:
            zf.writestr("Steins_Gate/SG.exe", b"MZ")
            zf.writestr("Steins_Gate/data/voice.bin", b"v")
            zf.writestr("Steins_Gate/savedata/s01.sav", b"s")
        self.assertEqual(scanner.inspect_archive_subitems(single_zip), [])

        # Unsupported extension (.rar) returns None so server delegates to Local Agent
        fake_rar = os.path.join(self.root, "Steins_Gate.rar")
        with open(fake_rar, "wb") as f:
            f.write(b"Rar!\x1a\x07\x00")
        self.assertIsNone(scanner.inspect_archive_subitems(fake_rar))

    def test_tgz_header_peek_and_subitems(self) -> None:
        """Verify fast .tgz header peeking and multi-game .tgz inspection."""
        tgz_path = os.path.join(self.root, "Key_Classics_001.tgz")
        inner_name = "[040428][CH] CLANNAD Full Voice.7z"
        with tarfile.open(tgz_path, "w:gz") as tf:
            data = b"synthetic-archive-payload"
            ti = tarfile.TarInfo(name=inner_name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))

        peeked = scanner.peek_tgz_first_member(tgz_path)
        self.assertEqual(peeked, inner_name)
        parsed = scanner.parse_tgz_inner_name(peeked)
        self.assertEqual(parsed["released"], "2004-04-28")
        self.assertEqual(parsed["title_jp"], "CLANNAD Full Voice")

        # Multi-game .tgz with 2 sub-folders
        multi_tgz = os.path.join(self.root, "Key_Classics_Pack.tgz")
        with tarfile.open(multi_tgz, "w:gz") as tf:
            for member_path, payload in [
                ("Key_Classics_Pack/CLANNAD/CLANNAD.exe", b"MZ1234"),
                ("Key_Classics_Pack/Steins_Gate/SG.exe", b"MZ5678"),
            ]:
                ti = tarfile.TarInfo(name=member_path)
                ti.size = len(payload)
                tf.addfile(ti, io.BytesIO(payload))

        subs = scanner.inspect_archive_subitems(multi_tgz)
        self.assertIsNotNone(subs)
        assert subs is not None
        self.assertEqual([s["name"] for s in subs], ["CLANNAD", "Steins_Gate"])


class TestServerAuthAndApi(_TempDbTestCase):
    def setUp(self) -> None:
        super().setUp()
        db.init_db(self.db_path)
        db.upsert_local_items(
            [
                {
                    "romaji_key": "CLANNAD",
                    "local_rel_path": "CLANNAD",
                    "local_exes": ["CLANNAD.exe"],
                    "local_size_gb": 6.8,
                }
            ]
        )
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.GalVaultHandler)
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=3.0)
        super().tearDown()

    def _req(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        hdrs = dict(headers or {})
        raw_body = None
        if body is not None:
            raw_body = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=raw_body,
            headers=hdrs,
            method=method,
        )
        try:
            with self._opener.open(req, timeout=5.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return int(resp.status), data
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw)
            except Exception:
                data = {"raw": raw}
            return int(exc.code), data

    def test_pbkdf2_pin_lock_unlock_and_agent_token(self) -> None:
        """Verify PBKDF2 PIN auth lifecycle: unlocked -> 401 locked -> unlock -> 200 + X-Agent-Token."""
        # 1. Initially unlocked
        code, st = self._req("GET", "/api/auth/status")
        self.assertEqual(code, 200)
        self.assertFalse(st["pin_enabled"])
        self.assertTrue(st["authenticated"])

        code, stats = self._req("GET", "/api/stats")
        self.assertEqual(code, 200)
        self.assertEqual(stats["total"], 1)

        # 2. Enable PIN (PBKDF2-SHA256)
        code, res = self._req("POST", "/api/auth/set_pin", {"new_pin": "246810"})
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertTrue(res["pin_enabled"])
        self.assertTrue(bool(db.get_meta("pin_salt")))
        self.assertTrue(bool(db.get_meta("pin_hash")))

        # 3. Unauthenticated request is blocked with 401
        code, blocked = self._req("GET", "/api/stats")
        self.assertEqual(code, 401)
        self.assertTrue(blocked.get("auth_required"))

        # 4. Wrong PIN fails with 401
        code, bad = self._req("POST", "/api/auth/unlock", {"pin": "000000"})
        self.assertEqual(code, 401)
        self.assertFalse(bad.get("ok"))

        # 5. Correct PIN unlocks and returns a valid session token
        code, good = self._req("POST", "/api/auth/unlock", {"pin": "246810"})
        self.assertEqual(code, 200)
        self.assertTrue(good["ok"])
        token = good["token"]
        self.assertTrue(len(token) >= 16)

        # 6. Authenticated request succeeds with 200
        code, stats2 = self._req("GET", "/api/stats", headers={"X-GalVault-Token": token})
        self.assertEqual(code, 200)
        self.assertEqual(stats2["total"], 1)

        # 7. X-Agent-Token protects agent routes when configured
        db.set_meta("agent_token", "demo_agent_secret_token")
        code, denied_agent = self._req(
            "POST",
            "/api/playtime/record",
            {"local_rel_path": "CLANNAD", "added_minutes": 10},
            headers={"X-Agent-Token": "wrong_token"},
        )
        self.assertEqual(code, 401)
        self.assertTrue(denied_agent.get("auth_required"))

        code, ok_agent = self._req(
            "POST",
            "/api/playtime/record",
            {"local_rel_path": "CLANNAD", "added_minutes": 10},
            headers={"X-Agent-Token": "demo_agent_secret_token"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(ok_agent["item"]["play_time_minutes"], 10)

        # 8. Disable PIN and verify open access is restored
        code, cleared = self._req(
            "POST",
            "/api/auth/set_pin",
            {"current_pin": "246810", "new_pin": ""},
            headers={"X-GalVault-Token": token},
        )
        self.assertEqual(code, 200)
        self.assertFalse(cleared["pin_enabled"])

        code, stats3 = self._req("GET", "/api/stats")
        self.assertEqual(code, 200)
        self.assertEqual(stats3["total_play_minutes"], 10)


if __name__ == "__main__":
    unittest.main()
