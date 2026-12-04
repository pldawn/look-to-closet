import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from validate import load_schema, validate_doc, nearest_color  # noqa: E402
from scan_secrets import scan  # noqa: E402

SCHEMA = load_schema(ROOT / "schema" / "public_fields.json")


def verdicts(name):
    doc = json.loads((ROOT / "examples" / name).read_text(encoding="utf-8"))
    _, results = validate_doc(doc, SCHEMA)
    return results


class ExamplesTest(unittest.TestCase):
    def test_pass_examples(self):
        for name in ("garment-pass.json", "strategy-pass.json", "palette-pass.json"):
            for r in verdicts(name):
                self.assertEqual(r["verdict"], "合格", f"{name}: {[str(i) for i in r['issues']]}")

    def test_fixable_example_gets_concrete_fixes(self):
        (r,) = verdicts("garment-fixable.json")
        self.assertEqual(r["verdict"], "可修", [str(i) for i in r["issues"]])
        fixed = r["fixed"]
        self.assertEqual(fixed["product_suitable_season"], ["春秋季"])
        self.assertEqual(fixed["product_primary_color_standard"], "#E9D8BE")
        self.assertIn(fixed["product_secondary_color_standard"], SCHEMA["colors"])
        self.assertEqual(fixed["product_sleeve_length"], "七分袖")
        self.assertEqual(fixed["price"], 200.0)
        _, again = validate_doc({"kind": "garment", "items": [fixed]}, SCHEMA)
        self.assertEqual(again[0]["verdict"], "合格", [str(i) for i in again[0]["issues"]])

    def test_reject_example_lists_reasons(self):
        (r,) = verdicts("garment-reject.json")
        self.assertEqual(r["verdict"], "拒收")
        text = "\n".join(str(i) for i in r["issues"])
        for key in ("product_clothes_type", "product_suitable_season", "product_primary_color_standard",
                    "product_sleeve_length", "product_front_garment_length_value", "style_mood",
                    "product_suitable_age"):
            self.assertIn(key, text)

    def test_nearest_color(self):
        self.assertEqual(nearest_color("#234053", SCHEMA["colors"]), "#234053")
        self.assertIn(nearest_color("#123457", SCHEMA["colors"]), SCHEMA["colors"])
        self.assertIsNone(nearest_color("枣红", SCHEMA["colors"]))

    def test_cli_exit_codes(self):
        run = lambda name: subprocess.run([sys.executable, str(ROOT / "scripts" / "validate.py"),
                                           str(ROOT / "examples" / name)], capture_output=True).returncode
        self.assertEqual(run("garment-pass.json"), 0)
        self.assertEqual(run("garment-fixable.json"), 1)
        self.assertEqual(run("garment-reject.json"), 2)

    def test_submit_dry_run_refuses_unvalidated(self):
        cmd = [sys.executable, str(ROOT / "scripts" / "submit.py"), "--kind", "garment", "--dry-run", "--json"]
        self.assertEqual(subprocess.run(cmd + [str(ROOT / "examples" / "garment-pass.json")], capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run(cmd + [str(ROOT / "examples" / "garment-fixable.json")], capture_output=True).returncode, 2)


class ExampleImagesTest(unittest.TestCase):
    def test_demo_images_exist_and_are_small_png(self):
        names = ["garment-flatlay.png", "look-full-body.png", "fixable-knit.png", "reject-collage.png"]
        for n in names:
            p = ROOT / "examples" / "images" / n
            data = p.read_bytes()
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"), n)
            self.assertLess(len(data), 5 * 1024 * 1024, n)

    def test_submit_dry_run_accepts_demo_image(self):
        cmd = [sys.executable, str(ROOT / "scripts" / "submit.py"), "--kind", "garment", "--dry-run",
               "--json", str(ROOT / "examples" / "garment-pass.json"),
               "--image", str(ROOT / "examples" / "images" / "garment-flatlay.png")]
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("garment-flatlay.png", r.stdout)


class LicenseTest(unittest.TestCase):
    def test_mit_license(self):
        self.assertTrue((ROOT / "LICENSE").read_text(encoding="utf-8").startswith("MIT License"))


class SecretScanTest(unittest.TestCase):
    def test_repo_has_no_secrets(self):
        self.assertEqual(scan(ROOT), [])


if __name__ == "__main__":
    unittest.main()
