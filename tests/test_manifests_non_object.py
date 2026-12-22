# =============================================================================
# SYNWAVE - tests/test_manifests_non_object.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
import json
import tempfile
import unittest
from pathlib import Path

from synwave_tools.manifests import scan


class NonObjectManifestTest(unittest.TestCase):
    def test_valid_json_that_is_not_an_object_does_not_break_the_scan(self):
        for text in ("[]", "[1, 2]", "null", "3", '"text"', "true"):
            with self.subTest(text=text), tempfile.TemporaryDirectory() as name:
                folder = Path(name)
                good = folder / "SYNWAVE-CORE"
                bad = folder / "SYNWAVE-ODD"
                good.mkdir()
                bad.mkdir()
                manifest = {"name": "SYNWAVE-CORE", "version": "0.0.1", "maturity": "scaffolding"}
                (good / "synwave.project.json").write_text(json.dumps(manifest), encoding="utf-8")
                (bad / "synwave.project.json").write_text(text, encoding="utf-8")
                rows, problems = scan(folder)
                self.assertEqual(rows, [("SYNWAVE-CORE", "0.0.1", "scaffolding")])
                self.assertEqual(len(problems), 1)
                self.assertTrue(problems[0].startswith("SYNWAVE-ODD:"))


if __name__ == "__main__":
    unittest.main()
