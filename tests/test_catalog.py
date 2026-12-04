import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from catalog_extract import (  # noqa: E402
    apply_chart,
    canon_fiber,
    clothes_types,
    cm_to_mm,
    gender_list,
    material_rows,
    merge_parts,
    overlay_params,
    season_list,
    shorten_name,
    class_from_title,
    sleeve_enum_from_cm,
)
from score_catalog import hex_close, same, score_docs  # noqa: E402


class CatalogRulesTest(unittest.TestCase):
    def test_sock_title_is_not_a_shoe(self):
        self.assertEqual(class_from_title("Tabio堆堆袜护腿雪地靴长筒袜"), "Socks")
        self.assertEqual(class_from_title("勃肯拖鞋"), "Shoes")
        self.assertEqual(class_from_title("天鹅绒连裤袜"), "Tights")

    def test_sleeve_cm_table(self):
        self.assertEqual(sleeve_enum_from_cm(57), "长袖")
        self.assertEqual(sleeve_enum_from_cm(25), "短袖")
        self.assertEqual(sleeve_enum_from_cm(44), "七分袖")
        self.assertEqual(sleeve_enum_from_cm(0), "无袖")

    def test_cuff_does_not_replace_sleeve(self):
        rec = {"制品袖长值": 25, "size_chart": {"袖长": 59, "袖口": 25, "衣长": 90, "size": "M", "unit": "cm"}}
        apply_chart(rec)
        self.assertEqual(rec["制品袖长值"], 59)
        self.assertEqual(rec["制品袖长"], "长袖")
        self.assertEqual(cm_to_mm(rec["制品袖长值"]), 590)

    def test_type_keeps_parent_and_child(self):
        self.assertEqual(clothes_types("休闲裤 > 牛仔裤"), ["休闲裤", "牛仔裤"])
        self.assertEqual(clothes_types(["休闲连衣裙 > 衬衫连衣裙"]), ["休闲连衣裙", "衬衫连衣裙"])

    def test_gender_list(self):
        self.assertEqual(gender_list("女性"), ["女"])
        self.assertEqual(gender_list(["男", "女"]), ["男", "女"])
        self.assertEqual(gender_list("男女同款"), ["男", "女"])

    def test_merge_prefers_richer_part_on_tie(self):
        thin = {"records": {"版型": "宽松版型", "名称": "短"}}
        rich = {"records": {k: "x" for k in range(8)}}
        rich["records"]["版型"] = "适身版型"
        rich["records"] = {**{f"k{i}": "x" for i in range(10)}, "版型": "适身版型"}
        merged = merge_parts([thin, rich])
        self.assertEqual(merged["版型"], "适身版型")

    def test_score_identical_and_name_paraphrase(self):
        gold = {
            "name": "深蓝色长袖条纹衬衫",
            "product_current_price": "58",
            "product_sleeve_length_value": 570,
            "product_basic_style": [0.1] * 15,
            "product_color_combination": {"product_primary_color": ["#4A6B8A"]},
            "_governance": {"note": "skip"},
        }
        pred = {
            "name": "深蓝色长袖条纹衬衫",
            "product_current_price": 58,
            "product_sleeve_length_value": 570.4,
            "product_basic_style": [0.2] * 15,
            "product_color_combination": {"product_primary_color": ["#4a6b8a"]},
        }
        sc = score_docs(pred, gold)
        self.assertEqual(sc["misses"], [])
        self.assertEqual(sc["ratio"], 1)

    def test_short_name_and_length_prior(self):
        rec = {
            "名称": "蓝白竖条纹双层棉纱长袖衬衫",
            "元类型": "衬衫",
            "制品袖长": "长袖",
            "花纹": ["条纹花纹"],
            "制品前衣长": "乳下围线至水平腰围线衣长",
            "制品前衣长值": 64,
            "领型类型": "衬衫领",
            "领口类型": "方领",
            "品牌": "无品牌/无注册商标",
        }
        apply_chart(rec)
        self.assertEqual(rec["制品前衣长"], "水平腰围线至腹围线衣长")
        self.assertEqual(rec["领口类型"], "圆领")
        shorten_name(rec, {"main_sku": {"color_name": "撞色条纹衬衫深蓝色"}, "title": ""})
        self.assertEqual(rec["名称"], "深蓝色长袖条纹衬衫")

    def test_listing_time_same_season(self):
        self.assertTrue(same("product_listing_time", "2025年秋季", "2025-09"))
        self.assertFalse(same("product_listing_time", "2025年秋季", "2025-06"))

    def test_material_split_and_season_and_color(self):
        rows = material_rows("聚酯纤维62.8% 羊毛22.6% 粘胶纤维12.2% 氨纶2.4%")
        names = [r["material_name"] for r in rows]
        self.assertEqual(names, ["聚酯纤维", "羊毛", "粘胶纤维", "氨纶"])
        paren = material_rows("聚酰胺纤维(锦纶)89.7% 氨纶7.5%")
        self.assertEqual([(r["material_name"], r["percent"]) for r in paren], [("锦纶", 89.7), ("氨纶", 7.5)])
        self.assertEqual([r["material_name"] for r in material_rows("95%棉5%氨纶")], ["棉", "氨纶"])
        self.assertEqual(canon_fiber("羊绒"), "羊绒")
        self.assertEqual(canon_fiber("莫代尔"), "莫代尔")
        self.assertEqual(season_list(["秋季"]), ["深秋季"])
        self.assertEqual(season_list("秋冬"), ["深秋季", "冬季"])
        self.assertEqual(set(season_list("四季通用")), {"春秋季", "夏季", "冬季"})
        self.assertIsNone(season_list("2026年夏季"))

    def test_overlay_does_not_clobber_better_values(self):
        rec = {
            "品牌": "白小鱼",
            "面料": "聚酯纤维62.8% 羊毛22.6% 粘胶纤维12.2% 氨纶2.4%",
            "适用季节": ["深秋季", "冬季"],
            "尺码": "M",
            "size_chart": {"size": "M", "unit": "cm", "裤长": 99, "腰围": 68},
        }
        overlay_params(rec, {
            "品牌": "某某旗舰店",
            "面料": "氨纶100%",
            "适用季节": "2026年夏季",
            "size_chart": {"size": "L", "unit": "cm", "裤长": 102, "腰围": 72},
        }, {"brand": "白小鱼", "main_sku": {"size": "M"}})
        self.assertEqual(rec["品牌"], "白小鱼")
        self.assertIn("羊毛", rec["面料"])
        self.assertEqual(rec["适用季节"], ["深秋季", "冬季"])
        self.assertEqual(rec["size_chart"]["size"], "M")
        self.assertTrue(hex_close("#B0B0B0", "#bfbfbf"))
        self.assertFalse(hex_close("#4A90E2", "#4A6B8A"))

    def test_prompts_exist(self):
        for name in ("TopPrompt.full.md", "ShoesPrompt.full.md", "SocksPrompt.full.md", "TightsPrompt.full.md"):
            self.assertTrue((ROOT / "prompts" / name).is_file(), name)
        table = json.loads((ROOT / "schema" / "prototype_sizes.json").read_text(encoding="utf-8"))
        self.assertIn("M", table["女"]["上装"])


if __name__ == "__main__":
    unittest.main()
