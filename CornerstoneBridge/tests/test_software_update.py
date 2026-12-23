"""Bridge 整包更新收包校验与 pending 确认。"""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cornerstone_bridge.software_update import (
    accept_upload,
    authorize_token,
    confirm_install,
    dismiss_pending,
    generate_update_token,
    get_update_token,
    mask_update_token,
    safe_setup_name,
    set_update_token,
)


class SoftwareUpdateTests(unittest.TestCase):
    def test_safe_name(self) -> None:
        name = safe_setup_name("CornerstoneMock-Setup-1.0.0-20261109-abc1234.exe")
        self.assertTrue(name.endswith(".exe"))
        with self.assertRaises(ValueError):
            safe_setup_name("../x.exe")

    def test_authorize_token(self) -> None:
        with mock.patch.dict(os.environ, {"CORNERSTONE_UPDATE_TOKEN": "secret-token"}, clear=False):
            self.assertTrue(authorize_token("secret-token"))
            self.assertFalse(authorize_token("wrong"))
            self.assertFalse(authorize_token(""))

    def test_accept_upload_pending_not_auto_install(self) -> None:
        import cornerstone_bridge.software_update as su

        payload = b"mock-setup-bytes"
        digest = hashlib.sha256(payload).hexdigest()
        name = "CornerstoneMock-Setup-1.2.3-20990101-deadbee.exe"
        with su._STATE_LOCK:
            su._STATE.update(
                {
                    "phase": "idle",
                    "ok": True,
                    "error": "",
                    "message": "",
                    "setup_path": "",
                }
            )

        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "stage"
            pending = Path(tmp) / "pending-update.json"
            with mock.patch.object(su, "_stage_dir", return_value=stage):
                with mock.patch.object(su, "_pending_path", return_value=pending):
                    with mock.patch.object(su, "_data_dir", return_value=Path(tmp)):
                        with mock.patch("cornerstone_bridge.software_update.threading.Thread") as thr:
                            ok = accept_upload(
                                payload,
                                setup_name=name,
                                sha256_hex=digest,
                                version="1.2.3",
                                build_id="20990101-deadbee",
                            )
                            self.assertTrue(ok.get("ok"), ok)
                            self.assertTrue(ok.get("pending"), ok)
                            self.assertEqual(ok.get("status", {}).get("phase"), "pending")
                            thr.assert_not_called()

                            busy = accept_upload(payload, setup_name=name, sha256_hex=digest)
                            # pending 允许替换；receiving/installing 才 busy — 此时仍 pending，可再次收包
                            self.assertTrue(busy.get("ok") or busy.get("error") in (None, "busy"), busy)

                            with su._STATE_LOCK:
                                su._STATE["phase"] = "installing"
                            blocked = accept_upload(payload, setup_name=name, sha256_hex=digest)
                            self.assertEqual(blocked.get("error"), "busy")

                            with su._STATE_LOCK:
                                su._STATE["phase"] = "idle"
                            bad = accept_upload(payload + b"x", setup_name=name, sha256_hex=digest)
                            self.assertFalse(bad.get("ok"))
                            self.assertEqual(bad.get("error"), "sha_mismatch")

    def test_mask_and_get_set_token(self) -> None:
        self.assertEqual(mask_update_token(""), "")
        masked = mask_update_token("abcdefghijklmnop")
        self.assertTrue(masked.startswith("abcd"))
        self.assertTrue(masked.endswith("mnop"))
        self.assertNotEqual(masked, "abcdefghijklmnop")
        gen = generate_update_token()
        self.assertGreaterEqual(len(gen), 16)
        with tempfile.TemporaryDirectory() as tmp:
            import cornerstone_bridge.software_update as su

            with mock.patch.object(su, "_data_dir", return_value=Path(tmp)):
                with mock.patch.object(su, "_persist_token_to_nssm", return_value=(True, "ok")):
                    with mock.patch.dict(os.environ, {}, clear=False):
                        os.environ.pop("CORNERSTONE_UPDATE_TOKEN", None)
                        empty = get_update_token(reveal=True)
                        self.assertFalse(empty.get("tokenConfigured"))
                        out = set_update_token("per-instrument-token-01", restart_service=False)
                        self.assertTrue(out.get("ok"), out)
                        got = get_update_token(reveal=True)
                        self.assertTrue(got.get("tokenConfigured"))
                        self.assertEqual(got.get("token"), "per-instrument-token-01")
                        self.assertEqual(os.environ.get("CORNERSTONE_UPDATE_TOKEN"), "per-instrument-token-01")

    def test_dismiss_and_confirm_no_pending(self) -> None:
        import cornerstone_bridge.software_update as su

        with su._STATE_LOCK:
            su._STATE.update({"phase": "idle", "ok": True, "setup_path": "", "message": ""})
        with tempfile.TemporaryDirectory() as tmp:
            pending = Path(tmp) / "pending-update.json"
            with mock.patch.object(su, "_pending_path", return_value=pending):
                with mock.patch.object(su, "_data_dir", return_value=Path(tmp)):
                    with mock.patch.object(su, "_load_pending", return_value=None):
                        out = dismiss_pending()
                        self.assertTrue(out.get("ok"))
                        missing = confirm_install()
                        self.assertEqual(missing.get("error"), "no_pending")

    def test_confirm_client_spawn_claims_once(self) -> None:
        import cornerstone_bridge.software_update as su

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            setup = root / "CornerstoneMock-Setup-1.1.5-20990101-deadbee.exe"
            setup.write_bytes(b"setup-bytes")
            script = root / "update-apply.ps1"
            script.write_text("# mock", encoding="utf-8")
            pending = {
                "setup_name": setup.name,
                "setup_path": str(setup),
                "sha256": "a" * 64,
                "version": "1.1.5",
                "build_id": "20990101-deadbee",
            }
            with su._STATE_LOCK:
                su._STATE.update(
                    {
                        "phase": "pending",
                        "ok": True,
                        "setup_path": str(setup),
                        "setup_name": setup.name,
                        "version": "1.1.5",
                        "build_id": "20990101-deadbee",
                        "sha256": "a" * 64,
                        "message": "pending",
                    }
                )
            with mock.patch.object(su, "_data_dir", return_value=root):
                with mock.patch.object(su, "_pending_path", return_value=root / "pending-update.json"):
                    with mock.patch.object(su, "_apply_status_path", return_value=root / "status.json"):
                        with mock.patch.object(su, "_find_update_apply_script", return_value=script):
                            with mock.patch.object(su, "_load_pending", return_value=pending):
                                with mock.patch.object(su, "_spawn_update_apply") as spawn:
                                    first = confirm_install(client_spawn=True)
                                    self.assertTrue(first.get("ok"), first)
                                    self.assertTrue(first.get("client_spawn"))
                                    self.assertEqual(first.get("setup_path"), str(setup))
                                    spawn.assert_not_called()
                                    second = confirm_install(client_spawn=True)
                                    # pending 已清，且 phase=installing
                                    self.assertIn(second.get("error"), ("busy", "no_pending"))
                                    spawn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
