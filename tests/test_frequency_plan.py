# =============================================================================
# SYNWAVE - tests/test_frequency_plan.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The converter figures and variant names here are INVENTED for the tests; they describe no hardware."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from synwave_tools.frequency_plan import CONFIG_VARIABLE, main, plan

# INVENTED figures; the real ones stay in a private file outside the repository.
CONFIG = {"useful_share": 0.5, "variants": {
    "DEMO-LO": {"dac_mhz": 1000, "rate_msps": 100, "lo_mhz": 294, "both_bands": False},
    "DEMO-DIRECT": {"dac_mhz": 5000, "rate_msps": 400, "lo_mhz": None, "centre_mhz": 150, "both_bands": True},
}}


def profile(variant, *carriers):
    return {"variant": variant, "carriers": [{"mode": mode, "frequency_mhz": frequency} for mode, frequency in carriers]}


def report_of(variant, *carriers):
    return plan(profile(variant, *carriers), CONFIG)


def products(report, level):
    return {item["product"] for item in report["findings"] if item["level"] == level}


class FrequencyPlanTest(unittest.TestCase):
    def test_the_figures_of_a_variant_with_an_oscillator(self):
        rows = report_of("DEMO-LO", ("FM", 90.0), ("FM", 100.0))["carriers"]
        self.assertEqual([r["baseband_mhz"] for r in rows], [-204.0, -194.0])
        self.assertEqual([r["image_mhz"] for r in rows], [498.0, 488.0])
        self.assertEqual([r["dac_replica_mhz"] for r in rows], [796.0, 806.0])
        self.assertEqual([r["offset_from_centre_mhz"] for r in rows], [-5.0, 5.0])

    def test_the_figures_of_a_variant_with_a_digital_centre(self):
        row = report_of("DEMO-DIRECT", ("FM", 98.0))["carriers"][0]
        self.assertEqual((row["baseband_mhz"], row["dac_replica_mhz"]), (-52.0, 4902.0))
        self.assertNotIn("image_mhz", row)

    def test_a_product_on_a_carrier_is_a_warning_and_nothing_is_validated(self):
        report = report_of("DEMO-LO", ("FM", 98.0))
        self.assertIn("second harmonic of the baseband", products(report, "WARNING"))
        self.assertEqual((report["result"], report["validated"]), ("WARNING", False))

    def test_both_bands_and_bandwidth_follow_the_file(self):
        both = (("FM", 98.0), ("DAB", 202.928))
        self.assertEqual(products(report_of("DEMO-LO", *both), "BLOCK"), {"mode", "bandwidth"})
        self.assertEqual(products(report_of("DEMO-DIRECT", *both), "BLOCK"), set())

    def test_carriers_outside_the_band_or_on_top_of_each_other_are_refused(self):
        self.assertEqual(products(report_of("DEMO-DIRECT", ("FM", 108.0)), "BLOCK"), {"carrier"})
        self.assertEqual(products(report_of("DEMO-DIRECT", ("FM", 98.0), ("FM", 98.1)), "BLOCK"), {"overlap"})
        self.assertEqual(products(report_of("DEMO-DIRECT", ("FM", 98.0), ("FM", 98.2)), "BLOCK"), set())

    def test_third_order_products_are_named(self):
        report = report_of("DEMO-DIRECT", ("FM", 98.0), ("FM", 99.0), ("FM", 100.0))
        self.assertIn("third order intermodulation", products(report, "WARNING"))

    def test_a_malformed_profile_is_an_error(self):
        for bad in (None, {}, profile("DEMO-NONE", ("FM", 98)), {"variant": "DEMO-LO", "carriers": []},
                    profile("DEMO-LO", ("AM", 1.0)), profile("DEMO-LO", ("FM", float("nan"))),
                    profile("DEMO-LO", ("FM", True))):
            with self.assertRaises(ValueError):
                plan(bad, CONFIG)

    def test_a_missing_figure_in_the_variants_file_is_an_error(self):
        good = CONFIG["variants"]["DEMO-LO"]
        broken = [None, {}, {"useful_share": 0.5}, {"useful_share": 2, "variants": {"DEMO-LO": good}}]
        for key in good:
            broken.append({"useful_share": 0.5, "variants": {"DEMO-LO": {k: v for k, v in good.items() if k != key}}})
        broken.append({"useful_share": 0.5, "variants": {"DEMO-LO": dict(good, lo_mhz=None)}})
        for config in broken:
            with self.assertRaises(ValueError, msg=config):
                plan(profile("DEMO-LO", ("FM", 98.0)), config)

    def test_the_command_line_and_where_the_figures_come_from(self):
        with tempfile.TemporaryDirectory() as folder:
            path, variants = Path(folder, "profile.json"), Path(folder, "variants.json")
            variants.write_text(json.dumps(CONFIG), encoding="utf-8")
            cases = ((profile("DEMO-LO", ("FM", 98.0)), 0), (profile("DEMO-LO", ("FM", 120.0)), 1), ([], 2))
            for document, code in cases:
                path.write_text(json.dumps(document), encoding="utf-8")
                for extra in ([], ["--json"]):
                    for variable, arguments in (("", ["--variants", str(variants)]), (str(variants), [])):
                        with mock.patch.dict(os.environ, {CONFIG_VARIABLE: variable}), \
                                contextlib.redirect_stdout(io.StringIO()):
                            self.assertEqual(main([str(path), *arguments, *extra]), code)
            path.write_text(json.dumps(profile("DEMO-LO", ("FM", 98.0))), encoding="utf-8")
            with mock.patch.dict(os.environ, {CONFIG_VARIABLE: ""}), contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main([str(path)]), 2)
            self.assertIn("no variants file", output.getvalue())


if __name__ == "__main__":
    unittest.main()
