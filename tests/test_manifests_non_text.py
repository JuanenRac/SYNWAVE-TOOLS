# =============================================================================
# SYNWAVE - tests/test_manifests_non_text.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from synwave_tools.__main__ import main
from synwave_tools.manifests import scan


class NonTextFieldsTest(unittest.TestCase):
    def test_a_value_that_is_not_a_string_is_shown_as_text(self):
        for value, shown in ((1, "1"), (None, "None"), (True, "True"), ([1], "[1]")):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as name:
                folder = Path(name)
                checkout = folder / "SYNWAVE-CORE"
                checkout.mkdir()
                manifest = {"name": "SYNWAVE-CORE", "version": value, "maturity": value}
                (checkout / "synwave.project.json").write_text(json.dumps(manifest), encoding="utf-8")
                rows, problems = scan(folder)
                self.assertEqual(rows, [("SYNWAVE-CORE", shown, shown)])
                self.assertEqual(problems, [])
                self.assertTrue(all(isinstance(field, str) for field in rows[0]))
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(main([str(folder)]), 0)
                self.assertIn(shown, out.getvalue())

    def test_a_name_that_is_not_a_string_is_a_mismatch_not_a_crash(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            checkout = folder / "SYNWAVE-CORE"
            checkout.mkdir()
            manifest = {"name": 7, "version": "0.0.1", "maturity": "scaffolding"}
            (checkout / "synwave.project.json").write_text(json.dumps(manifest), encoding="utf-8")
            rows, problems = scan(folder)
            self.assertEqual(rows, [("7", "0.0.1", "scaffolding")])
            self.assertEqual(problems, ["SYNWAVE-CORE: the manifest says 7"])


if __name__ == "__main__":
    unittest.main()
