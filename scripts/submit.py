"""把校验过的待入库 JSON 提交到衣橱图鉴站的待审核区。

    export ATLAS_API=https://<SITE_DOMAIN>/api
    export ATLAS_PAT=atlas_pat_xxx          # 站点「接入方式」页登录后生成
    python scripts/submit.py --kind garment --json out.json --image look.jpg [--image b.png] [--dry-run]

提交前会先跑一遍本地校验，有「可修」「拒收」项就不发。令牌只从环境变量读，不接受命令行参数，避免进 shell 历史。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate import load_schema, validate_doc  # noqa: E402

SKILL_VERSION = "0.1.0"
MAX_IMAGES = 3
MAX_BYTES = 5 * 1024 * 1024
TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def build_payload(doc: dict, kind: str, images: list[Path], model: str) -> dict:
    if len(images) > MAX_IMAGES:
        raise ValueError(f"一次最多 {MAX_IMAGES} 张图")
    imgs = []
    for p in images:
        ctype = TYPES.get(p.suffix.lower())
        if not ctype:
            raise ValueError(f"{p}：只收 jpg / png / webp")
        data = p.read_bytes()
        if len(data) > MAX_BYTES:
            raise ValueError(f"{p}：超过 5 MB，请先压缩")
        imgs.append({"name": p.name, "content_type": ctype, "data_base64": base64.b64encode(data).decode("ascii")})
    items = doc["items"] if isinstance(doc, dict) else doc
    return {"kind": kind, "items": items, "images": imgs, "skill_version": SKILL_VERSION, "model_used": model}


def post(api: str, token: str, payload: dict) -> tuple[int, dict]:
    req = urllib.request.Request(
        api.rstrip("/") + "/submit.create",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except ValueError:
            return e.code, {"error": "HTTP_" + str(e.code)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="提交到衣橱图鉴站待审核区")
    ap.add_argument("--kind", required=True, choices=["garment", "strategy", "palette"])
    ap.add_argument("--json", required=True, type=Path)
    ap.add_argument("--image", action="append", type=Path, default=[])
    ap.add_argument("--model", default=os.environ.get("ATLAS_MODEL_USED", ""), help="解析用的模型名，记在提交里")
    ap.add_argument("--schema", type=Path)
    ap.add_argument("--dry-run", action="store_true", help="只校验并打印将要提交的摘要，不发请求")
    args = ap.parse_args(argv)

    doc = json.loads(args.json.read_text(encoding="utf-8"))
    kind, results = validate_doc(doc, load_schema(args.schema), args.kind)
    if kind != args.kind:
        print(f"--kind {args.kind} 与文件里的 kind {kind} 不一致", file=sys.stderr)
        return 2
    not_ok = [r for r in results if r["verdict"] != "合格"]
    if not_ok:
        for r in not_ok:
            print(f"[{r['verdict']}] items[{r['index']}]", file=sys.stderr)
            for i in r["issues"]:
                print(f"    {i}", file=sys.stderr)
        print("本地校验未通过，不提交。先用 scripts/validate.py --fix 处理可修项。", file=sys.stderr)
        return 2
    try:
        payload = build_payload(doc, kind, args.image, args.model)
    except (OSError, ValueError) as e:
        print(e, file=sys.stderr)
        return 2
    summary = {"kind": kind, "items": len(payload["items"]), "images": [i["name"] for i in payload["images"]],
               "skill_version": SKILL_VERSION, "model_used": args.model}
    if args.dry_run:
        print("dry-run，未提交：" + json.dumps(summary, ensure_ascii=False))
        return 0
    api, token = os.environ.get("ATLAS_API", ""), os.environ.get("ATLAS_PAT", "")
    if not api or not token:
        print("需要环境变量 ATLAS_API 和 ATLAS_PAT", file=sys.stderr)
        return 2
    status, body = post(api, token, payload)
    print(json.dumps({"http": status, **body}, ensure_ascii=False, indent=2))
    return 0 if status == 200 else 1


if __name__ == "__main__":
    sys.exit(main())
