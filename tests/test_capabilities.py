from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
sys.path.insert(0, str(ROOT))

from booktranslate import capabilities  # noqa: E402


def run(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    merged = dict(os.environ)
    if env:
        merged.update(env)
    return subprocess.run([PY, str(ROOT / "scripts" / "bt.py"), *args], cwd=str(ROOT), text=True, capture_output=True, env=merged)


class CapabilitiesTest(unittest.TestCase):
    def test_mobile_hides_embedding(self) -> None:
        with mock.patch.dict(os.environ, {"BT_DEVICE": "mobile", "BT_API_KEY": "", "BT_EMBEDDING_MODEL_PATH": ""}, clear=False):
            report = capabilities.detect()
        self.assertEqual(report["device"], "mobile")
        self.assertTrue(report["backends"]["lexical"]["available"])
        self.assertFalse(report["backends"]["embedding"]["available"])
        self.assertEqual(report["backends"]["embedding"]["reason"], "mobile_device")
        self.assertFalse(report["backends"]["llm"]["available"])
        self.assertEqual(capabilities.available_backends(report), ["lexical"])

    def test_llm_available_and_implemented(self) -> None:
        with mock.patch.dict(os.environ, {"BT_DEVICE": "desktop", "BT_API_KEY": "dummy", "BT_EMBEDDING_MODEL_PATH": ""}, clear=False):
            report = capabilities.detect()
        self.assertTrue(report["backends"]["llm"]["available"])
        self.assertTrue(report["backends"]["llm"]["implemented"])
        self.assertEqual(capabilities.available_backends(report), ["lexical", "llm"])

    def test_hash_embedding_provider_available(self) -> None:
        with mock.patch.dict(os.environ, {"BT_DEVICE": "mobile", "BT_EMBEDDING_PROVIDER": "hash", "BT_API_KEY": ""}, clear=False):
            report = capabilities.detect()
        self.assertTrue(report["backends"]["embedding"]["available"])
        self.assertEqual(report["backends"]["embedding"]["reason"], "hash_provider")
        self.assertIn("embedding", capabilities.available_backends(report))

    def test_capabilities_cli(self) -> None:
        result = run("align", "--capabilities", "--json", env={"BT_DEVICE": "mobile", "BT_API_KEY": ""})
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertIn("lexical", data["backends"])
        self.assertEqual(data["device"], "mobile")

    def test_select_lexical_saves_manifest_and_preference(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "book"
            prefs = Path(tmp) / "preferences.json"
            result = run("align", "--project", str(project), "--backend", "lexical", "--save", "--json",
                         env={"BT_DEVICE": "desktop", "BT_API_KEY": "", "BT_PREFERENCES_PATH": str(prefs)})
            self.assertEqual(result.returncode, 0, result.stderr)
            manifest = json.loads((project / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["alignment"]["backend"], "lexical")
            self.assertTrue(prefs.exists())

    def test_unavailable_backend_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "book"
            result = run("align", "--project", str(project), "--backend", "embedding",
                         env={"BT_DEVICE": "mobile", "BT_PREFERENCES_PATH": str(Path(tmp) / "p.json")})
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unavailable", result.stderr)

    def test_llm_backend_can_be_selected_with_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "book"
            result = run("align", "--project", str(project), "--backend", "llm", "--save",
                         env={"BT_DEVICE": "desktop", "BT_API_KEY": "dummy", "BT_PREFERENCES_PATH": str(Path(tmp) / "p.json")})
            self.assertEqual(result.returncode, 0, result.stderr)
            manifest = json.loads((project / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["alignment"]["backend"], "llm")


if __name__ == "__main__":
    unittest.main()
