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


class HostileManifestTest(unittest.TestCase):
    def _checkout(self, folder, name, content, binary=False):
        checkout = folder / name
        checkout.mkdir()
        target = checkout / "synwave.project.json"
        if binary:
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
        return checkout

    def test_unreadable_manifests_become_problems_not_crashes(self):
        cases = {
            "SYNWAVE-A": ("{not json", False),
            "SYNWAVE-B": ("", False),
            "SYNWAVE-C": (b"\xff\xfe\x00bad", True),
            "SYNWAVE-D": ('{"name": "SYNWAVE-D", "version": "0.0.1"}', False),
        }
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            for checkout, (content, binary) in cases.items():
                self._checkout(folder, checkout, content, binary)
            rows, problems = scan(folder)
        self.assertEqual(rows, [])
        self.assertEqual(len(problems), len(cases))
        self.assertTrue(all(problem.startswith("SYNWAVE-") for problem in problems))

    def test_name_mismatch_is_listed_and_reported(self):
        manifest = {"name": "SYNWAVE-OTHER", "version": "1.0.0", "maturity": "alpha"}
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            self._checkout(folder, "SYNWAVE-REAL", json.dumps(manifest))
            rows, problems = scan(folder)
        self.assertEqual(rows, [("SYNWAVE-OTHER", "1.0.0", "alpha")])
        self.assertEqual(problems, ["SYNWAVE-REAL: the manifest says SYNWAVE-OTHER"])

    def test_plain_files_and_other_names_are_ignored(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "SYNWAVE-FILE").write_text("not a checkout", encoding="utf-8")
            (folder / "OTHER-CORE").mkdir()
            self.assertEqual(scan(folder), ([], []))

    def test_missing_or_empty_folder_gives_nothing(self):
        with tempfile.TemporaryDirectory() as name:
            self.assertEqual(scan(Path(name)), ([], []))
            self.assertEqual(scan(Path(name) / "missing"), ([], []))

    def test_rows_come_out_sorted_by_checkout_name(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            for checkout in ("SYNWAVE-ZED", "SYNWAVE-ALPHA", "SYNWAVE-MID"):
                manifest = {"name": checkout, "version": "0.0.1", "maturity": "scaffolding"}
                self._checkout(folder, checkout, json.dumps(manifest))
            rows, problems = scan(folder)
        self.assertEqual([row[0] for row in rows], ["SYNWAVE-ALPHA", "SYNWAVE-MID", "SYNWAVE-ZED"])
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
