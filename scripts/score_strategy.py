"""策略质量检查。原则写在下面，校验器会调用这里。

只看提交 JSON，不联网，不读本机路径，不调用模型：

1. 穿法写一类穿法：有骨架、可换的层或颜色范围，句子里要出现「优先」「避免」「可换」「骨架」「不要」之一。
2. 不点名具体商品：不写「第一套 / 第二套 / 第三套」、货号、链接。
3. 不写模板句和元评论：本条聚焦、适合入库、检索信号、策略价值在于、未提及、无原文限定、不作推荐。
4. 广告、导航、版权套话直接拒。标题里不写年份和「新款 / 爆款 / 限时」。
5. 适用是裸枚举。每个维度最多 2 个。写了初秋、深秋这类细分季节，就不要同时写春秋季、夏季、冬季（这一项可以自动去掉粗季节）。
6. 关键词里若有「裙」或「裤」，标题或正文里也要有这个字。
7. 正文以中文为主。大段英文、空正文不能入库。

    python scripts/score_strategy.py out.json
退出码：0 合格；1 可修；2 拒收或输入错误。有效值仍以 scripts/validate.py 为准，提交前以它的结果为准。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

JUNK_RE = re.compile(
    r"(lorem ipsum|wikihow|click here|subscribe|newsletter|copyright|all rights reserved"
    r"|shop now|buy now|affiliate|link in bio|use my code|promo code)",
    re.I,
)
TEMPLATE_RE = re.compile(
    r"(本条聚焦|聚焦于|适合入库|可作为检索|检索信号|策略价值在于|入库时应"
    r"|覆盖\s*(Preference|Style|Silhouette|ColorScheme|Material|Assembly)"
    r"|覆盖[了]?[A-Za-z/ ]{0,40}维度)",
    re.I,
)
META_RE = re.compile(r"未提及|无原文限定|不作推荐|未在原文")
PRODUCT_RE = re.compile(r"第一套|第二套|第三套|货号|\bsku\b|https?://|www\.", re.I)
PROMO_RE = re.compile(r"20\d{2}|新款|爆款|限时")
CUE_RE = re.compile(r"优先|避免|可换|骨架|不要")
COARSE_SEASON = {"春秋季", "夏季", "冬季"}


def _issues_for(item: dict, schema: dict) -> list[dict]:
    """返回 {path, message, fix}。fix 为 None 表示不能自动改。"""
    if not isinstance(item, dict):
        return [{"path": "", "message": "应为对象", "fix": None}]
    issues: list[dict] = []
    name = item.get("name") if isinstance(item.get("name"), str) else ""
    content = item.get("content") if isinstance(item.get("content"), str) else ""
    blob = f"{name}\n{content}"

    if content and not CUE_RE.search(content):
        issues.append({"path": "content", "message": "穿法要写出骨架、可换层或取舍，句子里要有「优先」「避免」「可换」「骨架」「不要」之一", "fix": None})
    if content and JUNK_RE.search(content):
        issues.append({"path": "content", "message": "含广告、导航或版权套话", "fix": None})
    if content and TEMPLATE_RE.search(content):
        issues.append({"path": "content", "message": "含入库说明或检索模板句，穿法里不要写这些", "fix": None})
    if content and META_RE.search(content):
        issues.append({"path": "content", "message": "含「未提及 / 无原文限定」这类元评论，缺的信息直接不写", "fix": None})
    if content and PRODUCT_RE.search(content):
        issues.append({"path": "content", "message": "点了具体套次、货号或链接，策略只写一类穿法", "fix": None})
    if content:
        letters = sum(1 for ch in content if "A" <= ch <= "Z" or "a" <= ch <= "z")
        if len(content) > 200 and letters / len(content) > 0.55:
            issues.append({"path": "content", "message": "大段是英文，穿法用中文写", "fix": None})
    if name and (PROMO_RE.search(name) or PRODUCT_RE.search(name)):
        issues.append({"path": "name", "message": "标题含年份、促销词、套次或链接", "fix": None})

    fit = item.get("fit")
    if isinstance(fit, list):
        groups = {}
        for field in schema.get("kinds", {}).get("strategy", []):
            if field.get("key") == "fit" and isinstance(field.get("groups"), dict):
                groups = field["groups"]
        by_group: dict[str, list] = {}
        for value in fit:
            for group, vals in groups.items():
                if value in vals:
                    by_group.setdefault(group, []).append(value)
        for group, vals in by_group.items():
            if len(vals) > 2:
                issues.append({"path": "fit", "message": f"{group} 写了 {len(vals)} 个，每个维度最多 2 个", "fix": None})
        has_fine = any(v not in COARSE_SEASON and _in_group(v, "季节", groups) for v in fit)
        has_coarse = any(v in COARSE_SEASON for v in fit)
        if has_fine and has_coarse:
            fixed = [v for v in fit if v not in COARSE_SEASON]
            issues.append({"path": "fit", "message": "写了细分季节时去掉春秋季、夏季、冬季", "fix": fixed})

    keywords = item.get("keyword")
    if isinstance(keywords, list):
        for i, word in enumerate(keywords):
            if not isinstance(word, str):
                continue
            if "裙" in word and "裙" not in blob:
                issues.append({"path": f"keyword[{i}]", "message": f"「{word}」含裙，标题和穿法里没有裙", "fix": None})
            if "裤" in word and "裤" not in blob:
                issues.append({"path": f"keyword[{i}]", "message": f"「{word}」含裤，标题和穿法里没有裤", "fix": None})
    return issues


def _in_group(value, group: str, groups: dict) -> bool:
    return value in (groups.get(group) or [])


def assess_item(item: dict, schema: dict) -> list[dict]:
    return _issues_for(item, schema)


def _verdict(issues: list[dict]) -> str:
    if not issues:
        return "合格"
    return "可修" if all(i.get("fix") is not None for i in issues) else "拒收"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="检查策略穿法是否达到入库质量")
    ap.add_argument("json", type=Path)
    ap.add_argument("--schema", type=Path)
    args = ap.parse_args(argv)
    here = Path(__file__).resolve().parent
    schema_path = args.schema or (here.parent / "schema" / "public_fields.json")
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        doc = json.loads(args.json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"输入错误：{e}", file=sys.stderr)
        return 2
    if isinstance(doc, dict) and "items" in doc:
        if doc.get("kind") not in (None, "strategy"):
            print("这个脚本只检查 kind=strategy", file=sys.stderr)
            return 2
        items = doc["items"]
    elif isinstance(doc, list):
        items = doc
    else:
        print("输入应为 {kind, items} 或 items 数组", file=sys.stderr)
        return 2
    verdicts = []
    for n, item in enumerate(items):
        issues = assess_item(item, schema)
        verdict = _verdict(issues)
        verdicts.append(verdict)
        print(f"[{verdict}] items[{n}]")
        for issue in issues:
            extra = ""
            if issue.get("fix") is not None:
                extra = "（建议改为 " + json.dumps(issue["fix"], ensure_ascii=False) + "）"
            print(f"    {issue['path']}：{issue['message']}{extra}")
    summary = "、".join(f"{v} {verdicts.count(v)}" for v in ("合格", "可修", "拒收") if v in verdicts)
    print(f"共 {len(items)} 项：{summary or '合格 0'}")
    return 2 if "拒收" in verdicts else 1 if "可修" in verdicts else 0


if __name__ == "__main__":
    sys.exit(main())
