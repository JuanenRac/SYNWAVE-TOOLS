# =============================================================================
# SYNWAVE - tests/test_tools_limits.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Exact limits, cut and damaged inputs and the command lines. Every converter figure here is INVENTED."""
import contextlib
import io
import json
import random
import tempfile
import unittest
from pathlib import Path

from synwave_tools import __main__ as listing
from synwave_tools.frequency_plan import main as plan_main, plan
from synwave_tools.records import check

# INVENTED figures; they describe no hardware.
CONFIG = {"useful_share": 1.0, "variants": {
    "DEMO": {"dac_mhz": 5000, "rate_msps": 40, "lo_mhz": None, "centre_mhz": 150, "both_bands": True}}}


def profile(*carriers):
    return {"variant": "DEMO", "carriers": [{"mode": mode, "frequency_mhz": mhz} for mode, mhz in carriers]}


def blocked(document, config=CONFIG):
    return {item["product"] for item in plan(document, config)["findings"] if item["level"] == "BLOCK"}


class PlanLimitsTest(unittest.TestCase):
    def test_the_lowest_and_highest_channel_of_a_band_are_inside_it(self):
        config = {"useful_share": 1.0, "variants": {"DEMO": dict(CONFIG["variants"]["DEMO"], rate_msps=1000)}}
        for mode, mhz in (("FM", 87.6), ("FM", 107.9), ("DAB", 174.928), ("DAB", 239.2)):
            self.assertNotIn("carrier", blocked(profile((mode, mhz)), config), (mode, mhz))
        for mode, mhz in (("FM", 87.59), ("FM", 107.91), ("DAB", 174.767), ("DAB", 239.233)):
            self.assertIn("carrier", blocked(profile((mode, mhz)), config), (mode, mhz))

    def test_the_bandwidth_is_accepted_at_its_edge_and_refused_past_it(self):
        # +/-20 MHz of reach around the fixed centre of 150 MHz; a FM channel takes 0.1 MHz to each side.
        self.assertNotIn("bandwidth", blocked(profile(("FM", 130.1))))
        self.assertIn("bandwidth", blocked(profile(("FM", 130.0))))

    def test_a_number_too_large_for_a_float_is_refused_and_not_a_crash(self):
        huge = 10 ** 400
        with self.assertRaises(ValueError):
            plan(profile(("FM", huge)), CONFIG)
        with self.assertRaises(ValueError):
            plan(profile(("FM", 98.0)), {"useful_share": 1.0,
                                         "variants": {"DEMO": dict(CONFIG["variants"]["DEMO"], dac_mhz=huge)}})

    def test_a_cut_profile_or_variants_file_ends_with_the_error_code(self):
        with tempfile.TemporaryDirectory() as folder:
            path, variants = Path(folder, "profile.json"), Path(folder, "variants.json")
            whole = json.dumps(profile(("FM", 98.0)))
            variants.write_text(json.dumps(CONFIG), encoding="utf-8")
            chooser = random.Random(5)
            for cut in sorted({0, 1, len(whole) - 1, *chooser.sample(range(len(whole)), 12)}):
                path.write_text(whole[:cut], encoding="utf-8")
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(plan_main([str(path), "--variants", str(variants)]), 2, cut)
                self.assertIn("FREQUENCY_PLAN=ERROR", output.getvalue())
            path.write_bytes(b"\xff\xfe\x00")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(plan_main([str(path), "--variants", str(variants)]), 2)


class StandInChecker:
    @staticmethod
    def load_schema(name):
        return name

    @staticmethod
    def errors(value, schema):
        return []


class SequenceTest(unittest.TestCase):
    def test_a_log_with_seeded_losses_reports_every_hole_and_nothing_else(self):
        chooser = random.Random(11)
        kept = sorted(chooser.sample(range(1, 200), 150))
        lines = [json.dumps({"source": "rf", "boot_id": "b1", "sequence": number}) for number in kept]
        missing = sum(after - before - 1 for before, after in zip(kept, kept[1:]))
        found = check(lines, "event", StandInChecker)
        self.assertEqual(sum(int(problem.split()[0]) for _, problem in found), missing)
        self.assertEqual(len(found), sum(after - before > 1 for before, after in zip(kept, kept[1:])))

    def test_after_a_step_back_the_count_follows_the_last_record(self):
        lines = [json.dumps({"source": "rf", "boot_id": "b1", "sequence": number}) for number in (7, 3, 4)]
        self.assertEqual(check(lines, "event", StandInChecker), [(2, "sequence 3 does not follow 7")])


class ListingTest(unittest.TestCase):
    def listing_of(self, folder):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = listing.main([str(folder)])
        return code, output.getvalue()

    def test_the_exit_code_follows_the_problems(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(self.listing_of(folder), (0, "0 repositories, 0 problems\n"))
            good = Path(folder, "SYNWAVE-DEMO")
            good.mkdir()
            (good / "synwave.project.json").write_text(
                json.dumps({"name": "SYNWAVE-DEMO", "version": "0.0.1", "maturity": "scaffolding"}), encoding="utf-8")
            code, text = self.listing_of(folder)
            self.assertEqual(code, 0)
            self.assertIn("1 repositories, 0 problems", text)
            Path(folder, "SYNWAVE-EMPTY").mkdir()
            code, text = self.listing_of(folder)
            self.assertEqual(code, 1)
            self.assertIn("PROBLEM SYNWAVE-EMPTY: FileNotFoundError", text)


if __name__ == "__main__":
    unittest.main()
