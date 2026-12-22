# =============================================================================
# SYNWAVE - tests/test_frequency_plan.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from synwave_tools.frequency_plan import main, plan


def profile(variant, *carriers):
    return {"variant": variant, "carriers": [{"mode": mode, "frequency_mhz": frequency} for mode, frequency in carriers]}


def products(report, level):
    return {item["product"] for item in report["findings"] if item["level"] == level}


class FrequencyPlanTest(unittest.TestCase):
    def test_the_eco_figures_at_the_band_edges(self):
        rows = plan(profile("ECO", ("FM", 87.6), ("FM", 107.9)))["carriers"]
        self.assertEqual([r["baseband_mhz"] for r in rows], [-212.4, -192.1])
        self.assertEqual([r["image_mhz"] for r in rows], [512.4, 492.1])
        self.assertEqual(rows[0]["dac_replica_mhz"], 770.64)
        dab = plan(profile("ECO", ("DAB", 174.928), ("DAB", 228.064)))
        self.assertEqual([r["baseband_mhz"] for r in dab["carriers"]], [-125.072, -71.936])
        self.assertEqual(products(dab, "BLOCK"), set())

    def test_the_baseband_harmonic_falls_on_the_channel_near_100_mhz(self):
        report = plan(profile("ECO", ("FM", 100.0)))
        self.assertIn("second harmonic of the baseband", products(report, "WARNING"))
        self.assertEqual((report["result"], report["validated"]), ("WARNING", False))

    def test_eco_refuses_both_bands_and_pro_takes_them(self):
        both = (("FM", 98.0), ("DAB", 202.928))
        self.assertLessEqual({"mode", "bandwidth"}, products(plan(profile("ECO", *both)), "BLOCK"))
        self.assertEqual(products(plan(profile("PRO", *both)), "BLOCK"), set())

    def test_carriers_outside_the_band_or_on_top_of_each_other_are_refused(self):
        self.assertEqual(products(plan(profile("PRO", ("FM", 108.0))), "BLOCK"), {"carrier"})
        self.assertEqual(products(plan(profile("PRO", ("FM", 98.0), ("FM", 98.1))), "BLOCK"), {"overlap"})
        self.assertEqual(products(plan(profile("PRO", ("FM", 98.0), ("FM", 98.2))), "BLOCK"), set())

    def test_third_order_products_are_named(self):
        report = plan(profile("PRO", ("FM", 98.0), ("FM", 99.0), ("FM", 100.0)))
        self.assertIn("third order intermodulation", products(report, "WARNING"))

    def test_eight_fm_and_five_dab_fit_the_pro(self):
        carriers = [("FM", 88.0 + 2.5 * n) for n in range(8)] + [("DAB", 174.928 + 1.712 * n) for n in range(5)]
        self.assertEqual(products(plan(profile("PRO", *carriers)), "BLOCK"), set())

    def test_a_malformed_profile_is_an_error(self):
        for bad in (None, {}, profile("MID", ("FM", 98)), {"variant": "ECO", "carriers": []},
                    profile("ECO", ("AM", 1.0)), profile("ECO", ("FM", float("nan"))), profile("ECO", ("FM", True))):
            with self.assertRaises(ValueError):
                plan(bad)

    def test_the_command_line(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "profile.json")
            cases = ((profile("ECO", ("FM", 98.0)), 0), (profile("ECO", ("FM", 120.0)), 1), ([], 2))
            for document, code in cases:
                path.write_text(json.dumps(document), encoding="utf-8")
                for extra in ([], ["--json"]):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(main([str(path), *extra]), code)


if __name__ == "__main__":
    unittest.main()
