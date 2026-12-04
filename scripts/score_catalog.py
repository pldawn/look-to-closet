"""对照两份目录 JSON（与入库 es 文档同形），计算字段复现比例。

    python scripts/score_catalog.py pred.json gold.json
    python scripts/score_catalog.py --batch pred_dir gold_dir

分母是对照文件里有值的叶子。分子是预测对上的叶子。
数值允许 5% 或 10 个单位（毫米）的误差；价格允许 0.05 元。
名称按改写后的相似度（≥0.62）算对上。基础风格 15 维平均绝对误差 ≤0.30 算一项。
上市时间只要年份相同、并且月份相同或季节相同（9 月对得上秋季），就算对上。
对照文件里的下划线开头字段不参与。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

HEX = re.compile(r"^#?[0-9A-Fa-f]{6}$")
NUM = re.compile(r"^-?\d+(\.\d+)?$")


def empty(v) -> bool:
    if v is None or v == "" or v == [] or v == {}:
        return True
    if isinstance(v, str) and v.strip() in {"NoValue", "null", "None", "无"}:
        return True
    if isinstance(v, list) and all(empty(x) for x in v):
        return True
    return False


def hex_close(a: str, b: str, tol: float = 36) -> bool:
    def rgb(h: str):
        s = norm_hex(h)[1:]
        return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))

    ra, rb = rgb(a), rgb(b)
    dist = sum((x - y) ** 2 for x, y in zip(ra, rb)) ** 0.5
    return dist <= tol


def norm_hex(v: str) -> str:
    s = v.strip().lower()
    if not s.startswith("#"):
        s = "#" + s
    return s


def norm_size(v: str) -> str:
    s = str(v).strip().upper().replace(" ", "")
    if s.endswith("码") and len(s) > 1:
        return s[:-1] + "码"
    return s


def norm_body(v: str) -> str:
    s = str(v).strip().upper().replace("丫", "Y")
    m = re.search(r"[YABC]", s)
    if not m:
        return str(v).strip()
    return m.group(0) + "体型"


def as_number(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str) and NUM.match(v.strip()):
        return float(v.strip())
    return None


def style_mae(a, b) -> float | None:
    if not (isinstance(a, list) and isinstance(b, list) and len(a) == len(b) == 15):
        return None
    try:
        return sum(abs(float(x) - float(y)) for x, y in zip(a, b)) / 15
    except (TypeError, ValueError):
        return None


_FIBER = (
    (("聚对苯二甲酸乙二酯", "聚酯纤维", "涤纶", "聚酯", "polyester"), "聚酯纤维"),
    (("聚氨酯弹性纤维", "氨纶", "弹性纤维", "spandex", "elastane"), "氨纶"),
    (("锦纶", "尼龙", "聚酰胺", "nylon", "polyamide"), "锦纶"),
    (("棉", "cotton"), "棉"),
    (("粘胶纤维", "粘胶", "粘纤", "人造丝"), "粘胶纤维"),
)


def canon_fiber(name: str) -> str:
    raw = (name or "").strip()
    folded = raw.lower()
    for keys, canon in _FIBER:
        if any(k.lower() in folded for k in keys):
            return canon
    return raw


def mat_set(v):
    rows = v if isinstance(v, list) else [v]
    out = set()
    for r in rows:
        if not isinstance(r, dict):
            continue
        name = canon_fiber(str(r.get("material_name") or r.get("成份") or ""))
        typ = str(r.get("material_type") or r.get("类型") or "").strip()
        pct = r.get("percent") if "percent" in r else r.get("占比")
        n = as_number(pct)
        pct_n = round(n, 1) if n is not None else None
        if name:
            out.add((name, typ, pct_n))
    return out


def mats_close(a, b) -> bool:
    left, right = mat_set(a), mat_set(b)
    if left == right:
        return True

    def align(rows):
        return {(name, pct) for name, typ, pct in rows}

    if align(left) != align(right):
        return False
    by = {}
    for name, typ, pct in right:
        by.setdefault((name, pct), set()).add(typ)
    for name, typ, pct in left:
        opts = by.get((name, pct), set())
        if typ in opts or "" in opts or "None" in opts or not typ:
            continue
        if any(not t or t in {"None", "null"} for t in opts):
            continue
        return False
    return True


def leaves(obj, prefix=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).startswith("_"):
                continue
            path = f"{prefix}.{k}" if prefix else k
            if k == "product_basic_style":
                yield path, v
                continue
            if k == "prototype_code" and isinstance(v, dict):
                for sub in ("height", "girth", "body_type"):
                    if not empty(v.get(sub)):
                        yield f"{path}.{sub}", v.get(sub)
                continue
            if isinstance(v, dict):
                yield from leaves(v, path)
                continue
            yield path, v
        return
    yield prefix, obj


def _listing(s: str):
    year_m = re.search(r"20\d{2}", s)
    year = int(year_m.group()) if year_m else None
    month = None
    dated = re.search(r"(20\d{2})[-/.年](\d{1,2})", s)
    if dated:
        month = int(dated.group(2))
    season = None
    for tag in ("春", "夏", "秋", "冬"):
        if tag in s:
            season = tag
            break
    if season is None and month:
        season = ("冬", "冬", "春", "春", "春", "夏", "夏", "夏", "秋", "秋", "秋", "冬")[month - 1]
    return year, month, season


def _seasons(v) -> set:
    if empty(v):
        return set()
    parts = [str(x) for x in v] if isinstance(v, list) else [str(v)]
    blob = "".join(parts)
    if "四季" in blob:
        return {"春秋季", "夏季", "冬季"}
    out = set()
    if "春秋" in blob:
        out.add("春秋季")
    elif "秋" in blob:
        out.add("深秋季")
    if "夏" in blob:
        out.add("夏季")
    if "冬" in blob:
        out.add("冬季")
    if "春" in blob and "春秋" not in blob:
        out.add("春秋季")
    return out


def same(path: str, gold, pred) -> bool:
    if path.endswith("product_basic_style"):
        mae = style_mae(gold, pred)
        return mae is not None and mae <= 0.30
    if path.endswith("product_suitable_season"):
        return _seasons(gold) == _seasons(pred) and bool(_seasons(gold))
    if path.endswith("product_listing_time") and isinstance(gold, str) and isinstance(pred, str):
        gy, gm, gs = _listing(gold)
        py, pm, ps = _listing(pred)
        if gy and py and gy == py and ((gm and pm and gm == pm) or (gs and ps and gs == ps)):
            return True
    if path.endswith("body_type"):
        return norm_body(gold) == norm_body(pred)
    if path.endswith("product_size") or path.endswith(".size"):
        return norm_size(gold).rstrip("码") == norm_size(pred).rstrip("码") or norm_size(gold) == norm_size(pred)
    gn, pn = as_number(gold), as_number(pred)
    if gn is not None and pn is not None and not isinstance(gold, list):
        tol = 0.05 if "price" in path else max(10.0, abs(gn) * 0.05)
        if "price" in path:
            tol = 0.05
        return abs(gn - pn) <= tol
    if isinstance(gold, str) and HEX.match(gold.strip()) and isinstance(pred, str) and HEX.match(pred.strip()):
        return hex_close(gold, pred)
    if isinstance(gold, list) and isinstance(pred, list):
        if gold and isinstance(gold[0], dict):
            return mats_close(gold, pred)
        gs, ps = [], []
        for x in gold:
            if empty(x):
                continue
            gs.append(x)
        for x in pred:
            if empty(x):
                continue
            ps.append(x)
        if gs and all(isinstance(x, str) and HEX.match(str(x).strip()) for x in gs + ps):
            if len(gs) != len(ps):
                return False
            used = set()
            for g in gs:
                hit = None
                for i, p in enumerate(ps):
                    if i in used:
                        continue
                    if hex_close(str(g), str(p)):
                        hit = i
                        break
                if hit is None:
                    return False
                used.add(hit)
            return True
        return set(map(str, gs)) == set(map(str, ps))
    if isinstance(gold, str) and isinstance(pred, str):
        g, p = gold.strip(), pred.strip()
        if g == p:
            return True
        if path.endswith(".name") or path == "name":
            return SequenceMatcher(None, g, p).ratio() >= 0.62
        if path.endswith((
            "product_design_theme",
            "product_suitable_function",
            "product_prints_meaning",
        )):
            return SequenceMatcher(None, g, p).ratio() >= 0.72
        return False
    return gold == pred


def score_docs(pred: dict, gold: dict) -> dict:
    pred_map = dict(leaves(pred))
    matched = 0
    total = 0
    misses = []
    for path, g in leaves(gold):
        if empty(g):
            continue
        total += 1
        p = pred_map.get(path)
        if same(path, g, p):
            matched += 1
        else:
            misses.append({"path": path, "gold": g, "pred": p})
    ratio = (matched / total) if total else 0.0
    return {"ratio": ratio, "matched": matched, "total": total, "misses": misses}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="对照目录 JSON 的字段复现比例")
    ap.add_argument("pred", nargs="?", type=Path)
    ap.add_argument("gold", nargs="?", type=Path)
    ap.add_argument("--batch", nargs=2, type=Path, metavar=("PRED_DIR", "GOLD_DIR"))
    ap.add_argument("--misses", type=int, default=12)
    args = ap.parse_args(argv)
    rows = []
    if args.batch:
        pred_dir, gold_dir = args.batch
        for pred in sorted(pred_dir.glob("*.json")):
            gold = gold_dir / pred.name
            if gold.is_file():
                rows.append((pred.stem, pred, gold))
        if not rows:
            print("没有同名的 json 可对照", file=sys.stderr)
            return 2
    elif args.pred and args.gold:
        rows.append((args.pred.stem, args.pred, args.gold))
    else:
        ap.error("需要 pred.json gold.json，或 --batch pred_dir gold_dir")
    matched = total = 0
    for name, pred_p, gold_p in rows:
        pred = json.loads(pred_p.read_text(encoding="utf-8"))
        gold = json.loads(gold_p.read_text(encoding="utf-8"))
        if isinstance(pred, dict) and pred.get("kind") == "catalog" and isinstance(pred.get("document"), dict):
            pred = pred["document"]
        sc = score_docs(pred, gold)
        matched += sc["matched"]
        total += sc["total"]
        print(f"{name}\t{sc['ratio']:.1%}\t{sc['matched']}/{sc['total']}")
        for m in sc["misses"][: args.misses]:
            gs = json.dumps(m["gold"], ensure_ascii=False)
            ps = json.dumps(m["pred"], ensure_ascii=False)
            if len(gs) > 80:
                gs = gs[:80] + "…"
            if len(ps) > 80:
                ps = ps[:80] + "…"
            print(f"  - {m['path']}: 对照 {gs} | 抽出 {ps}")
    if total:
        print(f"合计\t{matched / total:.1%}\t{matched}/{total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
