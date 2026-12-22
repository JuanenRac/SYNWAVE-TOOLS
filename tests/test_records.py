# =============================================================================
# SYNWAVE - tests/test_records.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""A stand-in SYNWAVE-CORE with the same two functions: the real schemas stay in their repository."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from synwave_tools.records import main

STAND_IN = '''
def load_schema(name):
    if name not in ("event", "telemetry"):
        raise OSError("unknown schema")
    return name


def errors(value, schema):
    return [] if isinstance(value, dict) and "sequence" in value else ["$: sequence is missing"]
'''


def event(sequence, source="rf", boot="b1"):
    return json.dumps({"source": source, "boot_id": boot, "sequence": sequence})


class RecordsTest(unittest.TestCase):
    def run_over(self, lines, schema="event", core=True):
        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder, "core", "src", "synwave_core")
            package.mkdir(parents=True)
            if core:
                (package / "schema.py").write_text(STAND_IN, encoding="utf-8")
            log = Path(folder, "log.jsonl")
            log.write_text("\n".join(lines) + "\n", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as output:
                code = main([str(log), "--core", str(Path(folder, "core")), "--schema", schema])
            return code, output.getvalue()

    def test_a_good_log_with_two_streams_passes(self):
        self.assertEqual(self.run_over([event(1), event(5, "pa"), "", event(2), event(1, boot="b2")])[0], 0)

    def test_bad_records_gaps_and_repeats_are_reported(self):
        code, text = self.run_over([event(1), "{", '{"source": "rf"}', event(4), event(4)])
        self.assertEqual(code, 1)
        for part in ("line 2: not a JSON document", "line 3: $: sequence is missing", "line 4: 2 events are missing",
                     "line 5: sequence 4 does not follow 4", "problems=4"):
            self.assertIn(part, text)

    def test_only_events_are_checked_for_sequence(self):
        self.assertEqual(self.run_over([event(1), event(9)], schema="telemetry")[0], 0)

    def test_no_checkout_or_unknown_schema_is_an_error(self):
        self.assertEqual(self.run_over([event(1)], core=False)[0], 2)
        self.assertEqual(self.run_over([event(1)], schema="other")[0], 2)


if __name__ == "__main__":
    unittest.main()
