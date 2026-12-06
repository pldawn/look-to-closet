"""按 public_fields.json 校验待入库 JSON，给出「合格 / 可修 / 拒收」。

同一份文件也作为公开版 skill 的 scripts/validate.py；改这里要同步过去（规则与站点 server/lib/validate.js 一致）。
不联网，只用标准库：
    python validate.py out.json                 # 校验
    python validate.py out.json --fix fixed.json # 可修项按建议改好另存
输入可以是 {"kind": "garment", "items": [...]}，也可以是一个 items 数组（配 --kind）。
退出码：0 全部合格；1 有可修项；2 有拒收项或输入错误。
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path

HEX = re.compile(r"^#[0-9A-F]{6}$")
META_KEYS = {"image_index"}
SEASON_FIX = {
    "春季": ["春秋季"], "秋季": ["春秋季"], "春秋": ["春秋季"], "春": ["春秋季"], "秋": ["春秋季"],
    "夏": ["夏季"], "冬": ["冬季"],
    "四季": ["春秋季", "夏季", "冬季"], "四季通用": ["春秋季", "夏季", "冬季"],
}
SLEEVE_BY_CM = [(8, "无袖"), (33, "短袖"), (42, "五分袖"), (53, "七分袖"), (64, "长袖"), (72, "遮手袖")]


def default_schema_path() -> Path:
    here = Path(__file__).resolve().parent
    for cand in (here.parent / "schema" / "public_fields.json", here / "public_fields.json"):
        if cand.exists():
            return cand
    return here.parent / "schema" / "public_fields.json"


def load_schema(path: Path | None = None) -> dict:
    return json.loads(Path(path or default_schema_path()).read_text(encoding="utf-8"))


def _empty(v) -> bool:
    return v is None or v == "" or (isinstance(v, list) and len(v) == 0)


def _decimals(n) -> int:
    s = repr(n)
    return len(s.split(".", 1)[1]) if "." in s and "e" not in s else 0


def _rgb(h: str):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def _lab(h: str):
    """sRGB → CIE Lab（D65）。就近标准色用色差，避免灰被吸成绿、深棕被吸成灰。"""
    def lin(c):
        c = c / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (lin(c) for c in _rgb(h))
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = (0.2126729 * r + 0.7151522 * g + 0.0721750 * b) / 1.0
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    def cube(t):
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116

    fx, fy, fz = cube(x), cube(y), cube(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def nearest_color(value, colors: dict):
    """把小写 hex、非标准 hex、中文色名映射到标准色表里的 hex；映射不了返回 None。"""
    if not isinstance(value, str):
        return None
    v = value.strip()
    if v.upper() in colors:
        return v.upper()
    by_name = {name: hx for hx, name in colors.items()}
    if v in by_name:
        return by_name[v]
    if re.fullmatch(r"#?[0-9A-Fa-f]{6}", v):
        target = _lab("#" + v.lstrip("#").upper())
        return min(colors, key=lambda hx: sum((a - b) ** 2 for a, b in zip(_lab(hx), target)))
    return None


class Issue:
    def __init__(self, path: str, message: str, fix=None, has_fix: bool = False):
        self.path, self.message, self.fix, self.has_fix = path, message, fix, has_fix

    def __str__(self):
        return f"{self.path}：{self.message}" + (f"（建议改为 {json.dumps(self.fix, ensure_ascii=False)}）" if self.has_fix else "")


def _enum_values(field: dict, ctx: dict):
    if "values" in field:
        return field["values"]
    if "values_by_class" in field:
        return field["values_by_class"].get(ctx.get("clothes_class"))
    return []


def _check_scalar(path, field, value, ctx, schema, issues, item=None):
    t = field["type"]
    if t == "enum":
        allowed = _enum_values(field, ctx)
        if allowed is None:
            issues.append(Issue(path, f"品类 {ctx.get('clothes_class') or '（空）'} 没有这个字段"))
            return
        if field.get("multi"):
            if not isinstance(value, list):
                fix = SEASON_FIX.get(value) if field["key"] in ("product_suitable_season", "season") else None
                if fix is None and value in allowed:
                    fix = [value]
                issues.append(Issue(path, "应为数组（可多选）", fix, fix is not None))
                return
            bad = [v for v in value if v not in allowed]
            if bad:
                fixed, ok = [], True
                for v in value:
                    if v in allowed:
                        fixed.append(v)
                    elif field["key"] in ("product_suitable_season", "season") and v in SEASON_FIX:
                        fixed.extend(SEASON_FIX[v])
                    else:
                        ok = False
                fixed = list(dict.fromkeys(fixed))
                issues.append(Issue(path, "、".join(f"「{v}」" for v in bad) + " 不在可选值里", fixed if ok else None, ok))
            return
        if value not in allowed:
            fix = None
            if field["key"] == "product_sleeve_length" and item and isinstance(item.get("product_sleeve_length_value"), (int, float)):
                fix = sleeve_enum_for_mm(item["product_sleeve_length_value"])
                fix = fix if fix in allowed else None
            issues.append(Issue(path, f"「{value}」不在可选值里", fix, fix is not None))
        return
    if t == "color_hex":
        if not (isinstance(value, str) and HEX.match(value) and value in schema["colors"]):
            fix = nearest_color(value, schema["colors"])
            issues.append(Issue(path, f"「{value}」不是标准色 hex（大写 #RRGGBB）", fix, fix is not None))
        return
    if t == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            issues.append(Issue(path, f"应为数字（单位 {field['unit']}）"))
            return
        lo, hi = field["range"]
        if value < lo or value > hi:
            issues.append(Issue(path, f"{value}{field['unit']} 超出范围 {lo}–{hi}"))
        if _decimals(value) > field.get("decimals", 0):
            fix = round(value, field.get("decimals", 0))
            if field.get("decimals", 0) == 0:
                fix = int(fix)
            issues.append(Issue(path, f"最多 {field.get('decimals', 0)} 位小数", fix, True))
        return
    if t == "text":
        if not isinstance(value, str):
            issues.append(Issue(path, "应为文本"))
            return
        lo, hi = field.get("length", [0, 10 ** 6])
        if not lo <= len(value) <= hi:
            issues.append(Issue(path, f"字数应在 {lo}–{hi}，实际 {len(value)}"))
        return
    if t == "boolean":
        if not isinstance(value, bool):
            issues.append(Issue(path, "应为 true / false"))
        return
    issues.append(Issue(path, f"未知类型 {t}"))


def validate_item(kind: str, item, schema: dict, prefix: str = "") -> list[Issue]:
    fields = schema["kinds"].get(kind)
    if fields is None:
        return [Issue(prefix + "kind", "只能是 " + " / ".join(schema["kinds"]))]
    if not isinstance(item, dict):
        return [Issue(prefix.rstrip("."), "应为对象")]
    issues: list[Issue] = []
    by_key = {f["key"]: f for f in fields}
    for k in item:
        if k not in by_key and k not in META_KEYS:
            issues.append(Issue(prefix + k, "未知字段"))
    ctx = {"clothes_class": item.get("clothes_class")}
    for f in fields:
        path = prefix + f["key"]
        v = item.get(f["key"])
        if _empty(v):
            if f.get("required"):
                issues.append(Issue(path, "必填"))
            continue
        if f.get("applies_to") and ctx["clothes_class"] not in f["applies_to"]:
            issues.append(Issue(path, f"品类 {ctx['clothes_class']} 不适用这个字段"))
            continue
        if f["type"] == "array":
            if not isinstance(v, list):
                issues.append(Issue(path, "应为数组"))
                continue
            lo, hi = f.get("length", [0, 10 ** 6])
            if not lo <= len(v) <= hi:
                issues.append(Issue(path, f"项数应在 {lo}–{hi}，实际 {len(v)}"))
            for i, x in enumerate(v):
                p = f"{path}[{i}]"
                if f.get("item_kind"):
                    issues.extend(validate_item(f["item_kind"], x, schema, p + "."))
                elif f.get("item_type") == "color_hex":
                    _check_scalar(p, {"type": "color_hex", "key": f["key"]}, x, ctx, schema, issues)
                elif f.get("item_type") == "text":
                    _check_scalar(p, {"type": "text", "key": f["key"], "length": f.get("item_length")}, x, ctx, schema, issues)
            continue
        _check_scalar(path, f, v, ctx, schema, issues, item)
    sleeve, sleeve_mm = item.get("product_sleeve_length"), item.get("product_sleeve_length_value")
    if isinstance(sleeve_mm, (int, float)) and not isinstance(sleeve_mm, bool) and sleeve and \
            not any(i.path == prefix + "product_sleeve_length" for i in issues):
        expect = sleeve_enum_for_mm(sleeve_mm)
        if expect != sleeve:
            issues.append(Issue(prefix + "product_sleeve_length",
                                f"袖长 {sleeve_mm / 10:g} 厘米应为「{expect}」，与「{sleeve}」不符", expect, True))
    if kind == "strategy" and isinstance(item, dict):
        from score_strategy import assess_item
        for row in assess_item(item, schema):
            issues.append(Issue(prefix + row["path"], row["message"], row.get("fix"), row.get("fix") is not None))
    return issues


def sleeve_enum_for_mm(mm: float) -> str:
    cm = mm / 10
    return next((name for limit, name in SLEEVE_BY_CM if cm < limit), "过长袖")


def verdict(issues: list[Issue]) -> str:
    if not issues:
        return "合格"
    return "可修" if all(i.has_fix for i in issues) else "拒收"


def _set_path(obj, path: str, value):
    parts = re.findall(r"[^.\[\]]+|\[\d+\]", path)
    cur = obj
    for p in parts[:-1]:
        cur = cur[int(p[1:-1])] if p.startswith("[") else cur[p]
    last = parts[-1]
    if last.startswith("["):
        cur[int(last[1:-1])] = value
    else:
        cur[last] = value


def apply_fixes(item: dict, issues: list[Issue], prefix: str) -> dict:
    fixed = copy.deepcopy(item)
    for i in issues:
        if i.has_fix:
            _set_path(fixed, i.path[len(prefix):], i.fix)
    return fixed


def validate_doc(doc, schema: dict, kind: str | None = None):
    if isinstance(doc, dict) and "items" in doc:
        kind = doc.get("kind", kind)
        items = doc["items"]
    elif isinstance(doc, list):
        items = doc
    else:
        raise ValueError("输入应为 {kind, items} 或 items 数组")
    if not kind:
        raise ValueError("缺少 kind（garment / strategy / palette）")
    results = []
    for n, it in enumerate(items):
        prefix = f"items[{n}]."
        issues = validate_item(kind, it, schema, prefix)
        results.append({"index": n, "verdict": verdict(issues), "issues": issues,
                        "fixed": apply_fixes(it, issues, prefix) if verdict(issues) == "可修" else None})
    return kind, results


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="按 public_fields.json 校验待入库 JSON")
    ap.add_argument("json", type=Path)
    ap.add_argument("--kind", choices=["garment", "strategy", "palette"])
    ap.add_argument("--schema", type=Path)
    ap.add_argument("--fix", type=Path, help="可修项按建议改好后写到这个文件")
    args = ap.parse_args(argv)
    try:
        schema = load_schema(args.schema)
        doc = json.loads(args.json.read_text(encoding="utf-8"))
        kind, results = validate_doc(doc, schema, args.kind)
    except (OSError, ValueError) as e:
        print(f"输入错误：{e}", file=sys.stderr)
        return 2
    for r in results:
        print(f"[{r['verdict']}] items[{r['index']}]")
        for i in r["issues"]:
            print(f"    {i}")
    if args.fix:
        items = [r["fixed"] if r["fixed"] is not None else (doc["items"] if isinstance(doc, dict) else doc)[r["index"]]
                 for r in results]
        args.fix.write_text(json.dumps({"kind": kind, "items": items}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"已写 {args.fix}")
    verdicts = {r["verdict"] for r in results}
    summary = "、".join(f"{v} {sum(1 for r in results if r['verdict'] == v)}" for v in ("合格", "可修", "拒收"))
    print(f"共 {len(results)} 项：{summary}")
    return 2 if "拒收" in verdicts else 1 if "可修" in verdicts else 0


if __name__ == "__main__":
    sys.exit(main())
