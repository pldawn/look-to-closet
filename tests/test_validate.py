import copy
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
        self.assertEqual(nearest_color("#e9d8be", SCHEMA["colors"]), "#E9D8BE")
        self.assertIn(nearest_color("#123457", SCHEMA["colors"]), SCHEMA["colors"])
        self.assertIsNone(nearest_color("枣红", SCHEMA["colors"]))
        # 色差映射：中性灰不要吸成绿，深棕不要吸成灰，和已入库标准色一致
        self.assertEqual(nearest_color("#C9C8C2", SCHEMA["colors"]), "#CDCDCD")
        self.assertEqual(nearest_color("#2F1D00", SCHEMA["colors"]), "#4C3A20")
        self.assertNotEqual(nearest_color("#124F96", SCHEMA["colors"]), "#005B8F")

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


class StrategyQualityTest(unittest.TestCase):
    def setUp(self):
        doc = json.loads((ROOT / "examples" / "strategy-pass.json").read_text(encoding="utf-8"))
        self.item = doc["items"][0]

    def _one(self, item):
        _, results = validate_doc({"kind": "strategy", "items": [item]}, SCHEMA)
        return results[0]

    def test_pass_example_meets_length(self):
        self.assertGreaterEqual(len(self.item["content"]), 100)
        self.assertLessEqual(len(self.item["content"]), 360)
        self.assertEqual(self._one(self.item)["verdict"], "合格")

    def test_named_look_and_template_are_rejected(self):
        named = copy.deepcopy(self.item)
        named["content"] = named["content"].replace("骨架", "第一套骨架")
        self.assertEqual(self._one(named)["verdict"], "拒收")
        templ = copy.deepcopy(self.item)
        templ["content"] = "本条聚焦 Assembly。" + templ["content"]
        text = "\n".join(str(i) for i in self._one(templ)["issues"])
        self.assertIn("content", text)
        self.assertEqual(self._one(templ)["verdict"], "拒收")

    def test_skirt_keyword_without_skirt_is_rejected(self):
        item = copy.deepcopy(self.item)
        item["keyword"] = ["直筒裙"]
        text = "\n".join(str(i) for i in self._one(item)["issues"])
        self.assertIn("keyword[0]", text)
        self.assertEqual(self._one(item)["verdict"], "拒收")

    def test_fine_and_coarse_season_is_fixable(self):
        item = copy.deepcopy(self.item)
        item["fit"] = ["女", "春秋季", "初秋季"]
        result = self._one(item)
        self.assertEqual(result["verdict"], "可修", [str(i) for i in result["issues"]])
        self.assertEqual(result["fixed"]["fit"], ["女", "初秋季"])

    def test_three_ages_are_rejected(self):
        item = copy.deepcopy(self.item)
        item["fit"] = ["青年", "中青年", "中年"]
        self.assertEqual(self._one(item)["verdict"], "拒收")

    def test_score_and_submit_accept_the_example(self):
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        score = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "score_strategy.py"), str(ROOT / "examples" / "strategy-pass.json")],
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(score.returncode, 0, score.stdout + score.stderr)
        submit = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "submit.py"), "--kind", "strategy", "--dry-run",
             "--json", str(ROOT / "examples" / "strategy-pass.json")],
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(submit.returncode, 0, submit.stderr)


class LicenseTest(unittest.TestCase):
    def test_mit_license(self):
        self.assertTrue((ROOT / "LICENSE").read_text(encoding="utf-8").startswith("MIT License"))


class SecretScanTest(unittest.TestCase):
    def test_repo_has_no_secrets(self):
        self.assertEqual(scan(ROOT), [])


if __name__ == "__main__":
    unittest.main()
