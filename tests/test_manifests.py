# =============================================================================
# SYNWAVE - tests/test_manifests.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
import json
import tempfile
import unittest
from pathlib import Path

from synwave_tools.manifests import scan


class ScanTest(unittest.TestCase):
    def test_reports_good_and_broken_checkouts(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            good = folder / "SYNWAVE-CORE"
            good.mkdir()
            manifest = {"name": "SYNWAVE-CORE", "version": "0.0.1", "maturity": "scaffolding"}
            (good / "synwave.project.json").write_text(json.dumps(manifest), encoding="utf-8")
            (folder / "SYNWAVE-EMPTY").mkdir()
            rows, problems = scan(folder)
            self.assertEqual(rows, [("SYNWAVE-CORE", "0.0.1", "scaffolding")])
            self.assertEqual(len(problems), 1)


if __name__ == "__main__":
    unittest.main()
