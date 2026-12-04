"""商品页长图 → 与图鉴目录同形的 JSON。

不依赖本目录以外的仓库。视觉模型 key 只从环境变量读取（DASHSCOPE_API_KEY）。

    python scripts/catalog_extract.py --image page.jpg --out out.json
    python scripts/catalog_extract.py --image page.jpg --out out.json --class Top

长图按高度切开再送给模型，不要把整页压成一张看不清字的小图。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
PROMPTS = ROOT / "prompts"
PROTOTYPES = ROOT / "schema" / "prototype_sizes.json"

TILE_H = 2400
TILE_OVERLAP = 200
TILE_BATCH = 4
MAX_TILE_BYTES = 5 * 1024 * 1024

CLASS_PROMPT = {
    "Top": "TopPrompt.full.md",
    "Skirt": "SkirtPrompt.full.md",
    "Dress": "DressPrompt.full.md",
    "Trousers": "TrousersPrompt.full.md",
    "Shoes": "ShoesPrompt.full.md",
    "Socks": "SocksPrompt.full.md",
    "Tights": "TightsPrompt.full.md",
    "Jumpsuit": "JumpsuitPrompt.full.md",
    "LegWarmer": "LegWarmerPrompt.full.md",
}
SEARCH_INDEX = {
    "Top": "top_index",
    "Skirt": "skirt_index",
    "Dress": "dress_index",
    "Trousers": "trousers_index",
    "Shoes": "shoes_index",
    "Socks": "socks_index",
    "Tights": "tights_index",
    "Jumpsuit": "jumpsuit_index",
    "LegWarmer": "legwarmer_index",
}
BASIC_STYLE_KEYS = (
    "性感、保守",
    "复杂、简约",
    "正式、悠闲",
    "有序、随性",
    "高贵、朴素",
    "成熟、童趣",
    "时尚、复古",
    "城市、田园",
    "梦幻、现实",
    "神圣、世俗",
    "运动、居家",
    "热情、冷淡",
    "活力、恬静",
    "阴柔、阳刚",
    "快乐、悲伤",
)
SLEEVE_CM = (
    (8, "无袖"),
    (33, "短袖"),
    (42, "五分袖"),
    (53, "七分袖"),
    (64, "长袖"),
    (72, "遮手袖"),
)
TOP_STRUCT = (
    "product_collar_type",
    "product_collar_neckline_type",
    "product_collar_neckline_decoration_type",
    "product_collar_meta_type",
    "product_sleeve_type",
    "product_sleeve_setting_line_type",
    "product_cuff_type",
    "product_placket_type",
    "product_shoulder_pad_type",
    "product_shoulder_coverage_type",
    "product_belt_type",
    "product_front_garment_length",
    "product_sleeve_length",
    "product_front_center_collar_depth",
)
MAT_TYPE_RULES = (
    (re.compile(r"羊绒|山羊绒|羊毛|马海毛"), "毛型织物"),
    (re.compile(r"蚕丝|真丝|桑蚕|绢丝"), "丝型织物"),
    (re.compile(r"亚麻|苎麻|大麻"), "麻型织物"),
    (re.compile(r"棉|牛仔"), "棉型织物"),
    (re.compile(r"皮毛|毛皮"), "皮毛"),
    (re.compile(r"人造革|PU|pu"), "PU"),
    (re.compile(r"牛皮|羊皮|猪皮|头层|皮革|绒面"), "皮革"),
    (re.compile(r"橡胶|牛筋|TPR|EVA|PVC|鞋底"), "橡胶"),
)
PAGE_RULES = """
【长图分段，必须遵守】
1. 只根据当前这几段里看得到的内容填。看不到的填 NoValue，不要沿用提示词里的示例数字。
2. 主 SKU 以顶部已选颜色和主图衣服为准。标题里的颜色词、袖长词不是事实。搭配的裤、腰带、包、鞋不要算进这件的颜色。
3. 尺码表只取已选中的那一档（或模特试穿那一档）。「根据购买习惯推荐」不是已选尺码。单位是厘米。
4. 表头「袖长」和「袖口」是两列。制品袖长值只填「袖长」。袖口、肩袖长、衣长都不要填进袖长。
5. 圆领、V领、方领、船领、一字领是领口类型，不是领型类型。领型只填衬衫领、翻领、立领这类。
6. 元类型若候选表里是「父类 > 子类」，必须输出整段，禁止只写子类。
7. 适用性别是数组，页面男女都有就写 ["男","女"]。
8. 颜色用 #rrggbb（小写）。看选中色块和主图，不看标题。
9. 适用年龄照页面写。页面没写、又不是童装婴装时，才填 ["青年","中青年"]。
10. 没有品牌或写着无品牌/无注册商标时，品牌填「无品牌/无注册商标」，不要用店铺名，不要写 other。
11. 没有货号填 N/A。名称不超过 24 字：颜色 + 关键结构 + 品类，去掉年份、新款、包邮、显瘦。
12. 只输出一个 JSON 对象，不要 markdown。
"""


def empty(v: Any) -> bool:
    if v is None:
        return True
    if isinstance(v, str) and v.strip() in {"", "NoValue", "null", "None", "无"}:
        return True
    if isinstance(v, list) and (not v or all(empty(x) for x in v)):
        return True
    if isinstance(v, dict) and not v:
        return True
    return False


def class_from_title(title: str) -> str:
    t = title or ""
    if any(k in t for k in ("连裤袜", "打底袜", "丝袜", "连体袜")):
        return "Tights"
    if "袜" in t and "鞋" not in t and "靴" not in t:
        return "Socks"
    if any(k in t for k in ("鞋", "靴", "乐福")):
        return "Shoes"
    if "连体" in t:
        return "Jumpsuit"
    if "连衣裙" in t or ("旗袍" in t and "衬衫" not in t and "上衣" not in t):
        return "Dress"
    if any(k in t for k in ("开衫", "罩衫", "衬衫", "衬衣", "针织衫", "打底衫", "吊带背心", "风衣", "外套", "大衣", "卫衣", "T恤")):
        return "Top"
    if "裤" in t:
        return "Trousers"
    if "裙" in t:
        return "Skirt"
    return "Top"


def sleeve_enum_from_cm(cm: float) -> str:
    for hi, name in SLEEVE_CM:
        if cm < hi:
            return name
    return "过长袖"


def parse_measure(raw: Any) -> Optional[float]:
    if empty(raw) or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        v = float(raw)
    else:
        s = re.sub(r"[^\d.]+", "", str(raw).strip())
        if not s:
            return None
        try:
            v = float(s)
        except ValueError:
            return None
    if v != v or v <= 0:
        return None
    return v


def cm_to_mm(raw: Any, *, shoe_len: bool = False, shoe_h: bool = False) -> Optional[float]:
    v = parse_measure(raw)
    if v is None:
        return None
    limit = 50 if shoe_len else 25 if shoe_h else 400
    if v < limit:
        v *= 10.0
    return round(v, 1)


def extract_json_obj(text: str) -> dict:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*", "", raw).strip()
        raw = re.sub(r"```$", "", raw).strip()
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    start = raw.find("{")
    if start < 0:
        raise ValueError("模型没有返回 JSON 对象")
    depth = 0
    for i in range(start, len(raw)):
        if raw[i] == "{":
            depth += 1
        elif raw[i] == "}":
            depth -= 1
            if depth == 0:
                obj = json.loads(raw[start : i + 1])
                if isinstance(obj, dict):
                    return obj
                break
    raise ValueError("模型返回的 JSON 无法解析")


def _ensure_network() -> None:
    """百炼域名不走系统代理。假 IP 时用公共 DNS 解析，不写死地址。"""
    import socket

    extras = "dashscope.aliyuncs.com,.aliyuncs.com,aliyuncs.com"
    for key in ("NO_PROXY", "no_proxy"):
        cur = (os.environ.get(key) or "").strip()
        parts = [p.strip() for p in cur.split(",") if p.strip()]
        for e in extras.split(","):
            if e not in parts:
                parts.append(e)
        os.environ[key] = ",".join(parts)
    if getattr(_ensure_network, "done", False):
        return
    orig = socket.getaddrinfo

    def fake(ip: str) -> bool:
        ip = (ip or "").lower()
        return ip in {"127.0.0.1", "::1"} or ip.startswith("198.18.") or ip.startswith("fdfe:dcba:9876:")

    cache: Dict[str, Optional[str]] = {}

    def resolve(host: str) -> Optional[str]:
        if host in cache:
            return cache[host]
        url = "https://223.5.5.5/resolve?" + urllib.parse.urlencode({"name": host, "type": "A"})
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/dns-json"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for ans in data.get("Answer") or []:
                if ans.get("type") == 1 and ans.get("data"):
                    cache[host] = str(ans["data"]).strip()
                    return cache[host]
        except Exception:
            pass
        cache[host] = None
        return None

    def getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):  # noqa: A002
        try:
            infos = orig(host, port, family, type, proto, flags)
        except OSError:
            infos = []
        bad = (not infos) or all(fake(i[4][0]) if i and i[4] else True for i in infos)
        h = str(host or "").lower()
        if bad and (h == "aliyuncs.com" or h.endswith(".aliyuncs.com")):
            ip = resolve(h)
            if ip:
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, int(port) if port else 0))]
        if not infos:
            return orig(host, port, family, type, proto, flags)
        return infos

    socket.getaddrinfo = getaddrinfo  # type: ignore[assignment]
    _ensure_network.done = True


def _vl(system: str, context: str, images: List[Path], model: str) -> dict:
    _ensure_network()
    import dashscope
    from dashscope import MultiModalConversation
    from http import HTTPStatus

    key = os.getenv("DASHSCOPE_API_KEY") or os.getenv("QWEN_KEY")
    if not key:
        raise RuntimeError("缺少环境变量 DASHSCOPE_API_KEY")
    contents = [{"image": str(p)} for p in images]
    contents.append({"text": context})
    messages = [
        {"role": "system", "content": [{"text": system}]},
        {"role": "user", "content": contents},
    ]
    last: Exception | None = None
    for attempt in range(3):
        resp = MultiModalConversation.call(
            model=model,
            messages=messages,
            response_format={"type": "json_object"},
            api_key=key,
        )
        status = getattr(resp, "status_code", None)
        if status == HTTPStatus.OK:
            output = resp.get("output") if hasattr(resp, "get") else getattr(resp, "output", None)
            content = ""
            choices = (output or {}).get("choices") or []
            if choices:
                content = choices[0].get("message", {}).get("content")
            if isinstance(content, list):
                content = next((s.get("text", "") for s in content if isinstance(s, dict) and "text" in s), "")
            if not isinstance(content, str):
                content = json.dumps(content, ensure_ascii=False)
            try:
                return extract_json_obj(content)
            except Exception as e:  # noqa: BLE001
                last = e
        else:
            code = getattr(resp, "code", None)
            msg = getattr(resp, "message", None)
            last = RuntimeError(f"视觉模型调用失败 status={status} code={code} message={msg}")
        if attempt < 2:
            time.sleep(min(20, 2 ** attempt * 3))
    raise last or RuntimeError("视觉模型调用失败")


def slice_page(src: Path, dest: Path) -> List[Path]:
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = None
    im = Image.open(src).convert("RGB")
    w, h = im.size
    if dest.exists():
        for old in dest.glob("tile_*.jpg"):
            old.unlink()
    dest.mkdir(parents=True, exist_ok=True)
    tiles: List[Path] = []
    y = 0
    i = 0
    step = max(400, TILE_H - TILE_OVERLAP)
    while y < h:
        y2 = min(h, y + TILE_H)
        crop = im.crop((0, y, w, y2))
        out = dest / f"tile_{i:02d}.jpg"
        crop.save(out, "JPEG", quality=85, optimize=True)
        if out.stat().st_size > MAX_TILE_BYTES:
            crop.save(out, "JPEG", quality=60, optimize=True)
        tiles.append(out)
        i += 1
        if y2 >= h:
            break
        y += step
    return tiles


def _records_of(part: dict) -> dict:
    if not isinstance(part, dict):
        return {}
    rec = part.get("records")
    if isinstance(rec, dict):
        return rec
    if any(k in part for k in ("元类型", "主体色", "名称", "当前价格")):
        return part
    return {}


def _vote_key(v: Any) -> str:
    try:
        return json.dumps(v, ensure_ascii=False, sort_keys=True)
    except TypeError:
        return str(v)


def _part_richness(part: dict) -> int:
    rec = _records_of(part)
    return sum(1 for v in rec.values() if not empty(v))


def merge_parts(parts: List[dict]) -> dict:
    buckets: Dict[str, List[tuple]] = {}
    charts: List[dict] = []
    for part in parts:
        rec = _records_of(part)
        rich = _part_richness(part)
        chart = part.get("size_chart") if isinstance(part.get("size_chart"), dict) else None
        if chart is None and isinstance(rec.get("size_chart"), dict):
            chart = rec.get("size_chart")
        if isinstance(chart, dict) and chart:
            charts.append(chart)
        for k, v in rec.items():
            if k in {"size_chart", "prototype_code"} or empty(v):
                continue
            buckets.setdefault(k, []).append((v, rich))
        proto = part.get("prototype_code")
        if isinstance(proto, dict) and parse_measure(proto.get("height")):
            buckets.setdefault("prototype_code", []).append((proto, rich))
    merged: Dict[str, Any] = {}
    for k, vals in buckets.items():
        tally: Dict[str, Any] = {}
        counts: Dict[str, int] = {}
        weight: Dict[str, int] = {}
        order: List[str] = []
        for v, rich in vals:
            key = _vote_key(v)
            tally[key] = v
            counts[key] = counts.get(key, 0) + 1
            weight[key] = max(weight.get(key, 0), rich)
            if key not in order:
                order.append(key)
        best = None
        best_key = (-1, -1, -1)
        for i, key in enumerate(order):
            rank = (counts[key], weight[key], -i)
            if rank > best_key:
                best_key = rank
                best = tally[key]
        merged[k] = best
    if charts:
        def richness(c: dict) -> int:
            n = 0
            for k, v in c.items():
                if k in {"size", "unit"}:
                    continue
                if parse_measure(v) is not None:
                    n += 1
            return n

        merged["size_chart"] = max(charts, key=richness)
    return merged


def _material_type(name: str, given: str = "") -> str:
    g = (given or "").strip()
    allowed = {
        "棉型织物", "麻型织物", "毛型织物", "丝型织物", "化学纤维织物",
        "皮毛", "皮革", "PU", "EVA", "橡胶", "非橡胶弹性体", "天然填料", "合成填料",
    }
    if g in allowed:
        return g
    for pat, typ in MAT_TYPE_RULES:
        if pat.search(name or ""):
            return typ
    return "化学纤维织物"


_FIBER = (
    (("聚对苯二甲酸乙二酯", "聚酯纤维", "涤纶", "聚酯"), "聚酯纤维"),
    (("聚氨酯弹性纤维", "氨纶", "弹性纤维"), "氨纶"),
    (("锦纶", "尼龙", "聚酰胺"), "锦纶"),
    (("粘胶纤维", "粘胶", "粘纤", "人造丝"), "粘胶纤维"),
    (("腈纶",), "腈纶"),
    (("羊毛",), "羊毛"),
    (("棉",), "棉"),
    (("桑蚕丝", "真丝", "蚕丝"), "桑蚕丝"),
    (("亚麻", "苎麻"), "亚麻"),
)
_NAME_PCT = re.compile(r"(?<![%％\d])([A-Za-z\u4e00-\u9fff]{1,24})\s*(\d+(?:\.\d+)?)\s*%")
_PCT_NAME = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*([A-Za-z\u4e00-\u9fff]{1,24})")
_SHOP_BRAND = ("店", "旗舰", "工作室", "官方", "专营")


def canon_fiber(name: str) -> str:
    raw = (name or "").strip()
    for keys, canon in _FIBER:
        if any(k in raw for k in keys):
            return canon
    return raw


def _percent_number(n: float):
    return int(n) if n == int(n) else n


def composition_rows(text: str) -> List[dict]:
    """从「锦纶89.7% 氨纶7.5%」「聚酰胺纤维(锦纶)89.7%」「95%棉」拆出纤维行。"""
    s = str(text or "").replace("％", "%")
    s = re.sub(r"[（(][^）)]*[）)]", "", s)
    spans = []
    for m in _NAME_PCT.finditer(s):
        spans.append((m.start(), m.end(), m.group(1), float(m.group(2))))
    for m in _PCT_NAME.finditer(s):
        if any(not (m.end() <= a or m.start() >= b) for a, b, _, _ in spans):
            continue
        spans.append((m.start(), m.end(), m.group(2), float(m.group(1))))
    spans.sort()
    out = []
    for _, _, piece, n in spans:
        piece = canon_fiber(piece)
        if not piece:
            continue
        out.append({
            "material_name": piece,
            "material_type": _material_type(piece),
            "percent": _percent_number(n),
        })
    return out


def material_rows(v: Any) -> List[dict]:
    if empty(v):
        return []
    rows = v if isinstance(v, list) else [v]
    out = []
    for r in rows:
        if isinstance(r, str):
            name = r.strip()
            if not name or name == "NoValue":
                continue
            found = composition_rows(name)
            if found:
                out.extend(found)
                continue
            out.append({"material_name": canon_fiber(name), "material_type": _material_type(name), "percent": 100})
            continue
        if not isinstance(r, dict):
            continue
        name = r.get("成份") or r.get("成分") or r.get("material_name")
        if empty(name):
            continue
        found = composition_rows(str(name))
        if found:
            out.extend(found)
            continue
        name = canon_fiber(str(name))
        pct = r.get("占比") if "占比" in r else r.get("percent")
        n = parse_measure(pct) if not empty(pct) else None
        if n is not None and n <= 1:
            n = n * 100
        item = {
            "material_name": str(name).strip(),
            "material_type": _material_type(str(name), str(r.get("类型") or r.get("material_type") or "")),
        }
        if n is None:
            item["percent"] = 100
        else:
            item["percent"] = int(n) if n == int(n) else n
        out.append(item)
    return out


def hexes(v: Any) -> Optional[List[str]]:
    out = []
    items = v if isinstance(v, list) else ([v] if v else [])
    for x in items:
        if empty(x):
            continue
        s = str(x).strip()
        m = re.search(r"#?[0-9A-Fa-f]{6}", s)
        if not m:
            continue
        h = m.group(0)
        if not h.startswith("#"):
            h = "#" + h
        out.append(h.lower())
    # 去重保序
    seen = set()
    uniq = []
    for h in out:
        if h not in seen:
            seen.add(h)
            uniq.append(h)
    return uniq or None


def season_list(v: Any) -> Optional[List[str]]:
    parts = []
    src = tokens(v) or ([] if empty(v) else [str(v)])
    for s in src:
        if re.search(r"20\d{2}", s):
            rest = re.sub(r"20\d{2}年?(?:春|夏|秋|冬)季?", "", s)
            rest = re.sub(r"20\d{2}年?", "", rest).strip(" ，,、")
            if rest:
                parts.append(rest)
            continue
        parts.append(s)
    blob = "".join(parts)
    if not blob and not empty(v) and not re.search(r"20\d{2}", str(v)):
        blob = str(v)
    if "四季" in blob:
        return ["春秋季", "夏季", "冬季"]
    out = []
    if "春秋" in blob:
        out.append("春秋季")
    elif "秋" in blob:
        out.append("深秋季")
    if "春" in blob and "春秋" not in blob and "深春" not in blob:
        out.append("春秋季")
    if "深春" in blob:
        out.append("深春季")
    if "夏" in blob:
        out.append("夏季")
    if "冬" in blob:
        out.append("冬季")
    if not out:
        for s in parts:
            if s and s not in out:
                out.append(s)
    return out or None


def tokens(v: Any) -> List[str]:
    if empty(v):
        return []
    if isinstance(v, list):
        out = []
        for x in v:
            out.extend(tokens(x))
        return out
    s = str(v).strip()
    if not s or s == "NoValue":
        return []
    parts = re.split(r"[、,，/|]+", s)
    return [p.strip() for p in parts if p.strip() and p.strip() != "NoValue"]


def gender_list(v: Any) -> Optional[List[str]]:
    raw = "".join(tokens(v)) if not isinstance(v, list) else ""
    src = tokens(v)
    blob = raw or "".join(src)
    found = []
    if "男" in blob:
        found.append("男")
    if "女" in blob:
        found.append("女")
    if not found:
        for s in src:
            if s in {"男", "男性"}:
                found.append("男")
            elif s in {"女", "女性"}:
                found.append("女")
    # 保序去重，男在女前仅当两个都有且原文男先出现
    out = []
    for x in found:
        if x not in out:
            out.append(x)
    return out or None


def clothes_types(v: Any) -> Optional[List[str]]:
    src = v if isinstance(v, list) else [v]
    out = []
    for item in src:
        if empty(item):
            continue
        s = str(item).strip()
        bits = re.split(r"\s*[>＞]\s*", s) if re.search(r"[>＞]", s) else [s]
        for b in bits:
            b = b.strip()
            if b and b not in out and b != "NoValue":
                out.append(b)
    return out or None


def pattern_list(v: Any) -> Optional[List[str]]:
    out = []
    for s in tokens(v):
        if not s.endswith("花纹"):
            s = s + "花纹"
        if s not in out:
            out.append(s)
    return out or None


def brand_of(v: Any) -> Optional[str]:
    if empty(v):
        return None
    s = str(v).strip()
    if s.lower() in {"other", "others", "未知", "无", "无品牌", "无注册商标", "无品牌/无注册商标"}:
        return "无品牌/无注册商标"
    if "无品牌" in s or "无注册商标" in s:
        return "无品牌/无注册商标"
    return s


def price_of(v: Any) -> Optional[str]:
    if empty(v):
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        n = float(v)
    else:
        m = re.search(r"\d+(?:\.\d+)?", str(v).replace(",", ""))
        if not m:
            return None
        n = float(m.group(0))
    if n == int(n):
        return str(int(n))
    return f"{n:.2f}".rstrip("0").rstrip(".")


def style_vec(v: Any) -> List[float]:
    d = v if isinstance(v, dict) else {}
    if isinstance(v, list) and len(v) == 15:
        out = []
        for x in v:
            try:
                out.append(float(x))
            except (TypeError, ValueError):
                out.append(0.0)
        return out
    out = []
    for k in BASIC_STYLE_KEYS:
        try:
            out.append(float(d.get(k, 0) or 0))
        except (TypeError, ValueError):
            out.append(0.0)
    return out


def normalize_body(v: Any) -> Optional[str]:
    if empty(v):
        return None
    s = str(v).strip().upper().replace("丫", "Y")
    m = re.search(r"[YABC]", s)
    if not m:
        return None
    return f"{m.group(0)}体型"


def parse_size_code(text: str):
    m = re.search(r"(\d{2,3})\s*/\s*(\d{2,3})\s*([YABCyabc])", text or "")
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), f"{m.group(3).upper()}体型"


def load_prototypes() -> dict:
    if not PROTOTYPES.is_file():
        return {}
    return json.loads(PROTOTYPES.read_text(encoding="utf-8"))


def prototype_from(rec: dict, clothes_class: str) -> Optional[dict]:
    if clothes_class in {"Shoes", "Socks", "LegWarmer"}:
        return None
    parsed = parse_size_code(str(rec.get("原型号型编码") or ""))
    if parsed:
        h, g, b = parsed
        return {"height": h, "girth": g, "body_type": b, "is_inferred": False}
    code = rec.get("prototype_code")
    if isinstance(code, dict) and parse_measure(code.get("height")):
        body = normalize_body(code.get("body_type"))
        return {
            "height": int(parse_measure(code.get("height"))),
            "girth": int(parse_measure(code.get("girth") or 0) or 0),
            "body_type": body,
            "is_inferred": True,
        }
    size = str(rec.get("尺码") or "").strip().upper()
    size = re.sub(r"码$", "", size)
    genders = gender_list(rec.get("适用性别")) or []
    gender = "女" if genders == ["女"] else "男"
    top = "下装" if clothes_class in {"Trousers", "Skirt"} else "上装"
    table = (load_prototypes().get(gender) or {}).get(top) or {}
    codes = table.get(size) or table.get(size.upper()) or []
    if not codes:
        return None
    chosen = codes[len(codes) // 2]
    parsed = parse_size_code(str(chosen))
    if not parsed:
        return None
    h, g, b = parsed
    return {"height": h, "girth": g, "body_type": b, "is_inferred": True}


_COLOR_WORDS = (
    "雾霾蓝", "灰蓝", "深蓝", "浅蓝", "藏青", "宝蓝", "米白", "乳白", "燕麦", "卡其",
    "焦糖", "咖啡", "墨绿", "浅灰", "深灰", "粉红", "玫红", "酒红", "姜黄", "橙黄",
    "杏色", "驼色", "黑色", "白色", "灰色", "蓝色", "绿色", "红色", "黄色", "紫色",
    "棕色", "橙色", "粉色", "米色", "褐色", "银色", "金色",
)
_NAME_FLUFF = ("双层", "棉纱", "新款", "包邮", "显瘦", "文艺", "复古", "竖条", "直播", "爆款", "2024", "2025", "2026", "2027")


def color_word(*texts: Any) -> str:
    for text in texts:
        blob = str(text or "")
        hit = ""
        for word in _COLOR_WORDS:
            if word in blob and len(word) > len(hit):
                hit = word
        if hit:
            return hit if hit.endswith("色") else hit + "色"
    return ""


def shorten_name(rec: dict, identity: dict) -> None:
    """促销标题收成「颜色 + 袖长/结构 + 品类」，品牌有才加在前面。"""
    cur = str(rec.get("名称") or "").strip()
    sku = identity.get("main_sku") if isinstance(identity.get("main_sku"), dict) else {}
    color = color_word(sku.get("color_name"), identity.get("title"), cur)
    sleeve = str(rec.get("制品袖长") or "").strip()
    if sleeve in {"NoValue", "无袖"}:
        sleeve = "" if sleeve == "NoValue" else sleeve
    pattern = ""
    for token in pattern_list(rec.get("花纹")) or []:
        if token.startswith("纯色"):
            continue
        pattern = token.replace("花纹", "")
        break
    types = clothes_types(rec.get("元类型")) or []
    kind = types[-1] if types else ""
    parts = []
    for bit in (color, sleeve, pattern, kind):
        if bit and bit not in "".join(parts):
            parts.append(bit)
    built = "".join(parts)
    brand = rec.get("品牌")
    if brand and brand != "无品牌/无注册商标" and brand not in built:
        built = str(brand) + built
    if not built:
        return
    fluffy = any(w in cur for w in _NAME_FLUFF) or len(cur) > max(24, len(built) + 2)
    if fluffy or not cur:
        rec["名称"] = built


def apply_chart(rec: dict) -> None:
    chart = rec.get("size_chart") if isinstance(rec.get("size_chart"), dict) else {}
    # 袖口列不能冒充袖长
    sleeve = chart.get("袖长")
    if parse_measure(sleeve) is not None:
        rec["制品袖长值"] = sleeve
    mapping = {
        "衣长": "制品前衣长值",
        "肩宽": "制品肩宽值",
        "胸围": "制品胸围线围值",
        "裙长": "制品裙长值",
        "裤长": "制品裤长值",
        "腰围": "制品腰围值",
        "臀围": "制品臀围值",
        "立裆": "制品立裆长值",
        "筒高": "制品筒高值",
        "袜长": "制品筒高值",
        "鞋长": "制品鞋长值",
        "脚长": "制品鞋长值",
        "跟高": "制品跟高值",
        "后帮高": "制品后帮高值",
    }
    for col, zh in mapping.items():
        if parse_measure(chart.get(col)) is not None and empty(rec.get(zh)):
            rec[zh] = chart.get(col)
    cm = parse_measure(rec.get("制品袖长值"))
    if cm is not None:
        # 模型有时把毫米填进「厘米」字段
        if cm > 120:
            cm = cm / 10.0
            rec["制品袖长值"] = cm
        rec["制品袖长"] = sleeve_enum_from_cm(cm)
    length = parse_measure(rec.get("制品前衣长值"))
    if length is not None and length > 120:
        length = length / 10.0
        rec["制品前衣长值"] = length
    short = {"未及胸围线衣长", "胸围线至乳下围线衣长", "乳下围线至水平腰围线衣长"}
    if length is not None and length >= 58 and str(rec.get("制品前衣长") or "") in short:
        rec["制品前衣长"] = "水平腰围线至腹围线衣长"
    collar = str(rec.get("领型类型") or "")
    neck = str(rec.get("领口类型") or "")
    blob = str(rec.get("名称") or "") + str(rec.get("原名称") or "")
    if collar in {"衬衫领", "翻领", "立领"} and neck == "方领" and "方领" not in blob:
        rec["领口类型"] = "圆领"


def clear_pack_colors(rec: dict) -> None:
    main = hexes(rec.get("主体色")) or []
    aux = hexes(rec.get("辅助色")) or []
    acc = hexes(rec.get("点缀色")) or []
    pattern = "".join(pattern_list(rec.get("花纹")) or [])
    uniq = {h.upper() for h in main + aux + acc}
    if "纯色" in pattern or len(uniq) <= 1:
        rec["辅助色"] = None
        rec["点缀色"] = None
        if main:
            rec["主体色"] = [main[0]]
        return
    main_set = {h.upper() for h in main}
    aux2 = [h for h in aux if h.upper() not in main_set]
    aux_set = {h.upper() for h in aux2}
    acc2 = [h for h in acc if h.upper() not in main_set and h.upper() not in aux_set]
    rec["主体色"] = main or None
    rec["辅助色"] = aux2 or None
    rec["点缀色"] = acc2 or None


def postprocess(rec: dict, identity: dict, clothes_class: str) -> dict:
    if identity.get("title") and empty(rec.get("名称")):
        rec["名称"] = identity.get("title")
    if empty(rec.get("品牌")) and identity.get("brand"):
        rec["品牌"] = identity.get("brand")
    if empty(rec.get("当前价格")) and identity.get("price"):
        rec["当前价格"] = identity.get("price")
    sku = identity.get("main_sku") if isinstance(identity.get("main_sku"), dict) else {}
    if empty(rec.get("尺码")) and sku.get("size") and str(sku.get("size")) not in {"NoValue", ""}:
        rec["尺码"] = sku.get("size")
    rec["品牌"] = brand_of(rec.get("品牌"))
    if empty(rec.get("货号")):
        rec["货号"] = "N/A"
    if empty(rec.get("适用年龄")):
        blob = json.dumps(rec, ensure_ascii=False)
        if not any(k in blob for k in ("婴", "童", "学前", "小学")):
            rec["适用年龄"] = ["青年", "中青年"]
    apply_chart(rec)
    shorten_name(rec, identity)
    clear_pack_colors(rec)
    if clothes_class == "Shoes":
        size = str(rec.get("尺码") or "").strip()
        if re.fullmatch(r"\d{2}(?:\.\d)?", size):
            rec["尺码"] = size + "码"
    return rec


SCALAR = {
    "上市时间": "product_listing_time",
    "下架时间": "product_delisting_time",
    "名称": "name",
    "设计主题": "product_design_theme",
    "适用功能": "product_suitable_function",
    "适用人群类型": "product_suitable_population_type",
    "适用气象状态": "product_suitable_weather_condition",
    "套装": "product_suit",
    "克重": "product_weight_per_square_meter",
    "悬垂性": "product_drape",
    "弹性": "product_elasticity",
    "透光性": "product_translucency",
    "光泽度": "product_luster",
    "平整度": "product_surface_flatness",
    "稀疏性": "product_sparsity",
    "透气性": "product_air_permeability",
    "保暖性": "product_warmth_retention",
    "吸湿性": "product_moisture_absorbency",
    "防水性": "product_water_resistance",
    "版型": "product_cutting_pattern",
    "制品轮廓": "product_silhouette",
    "制品腰线高度类型": "product_waistline_height",
    "尺码": "product_size",
    "领型类型": "product_collar_type",
    "领口类型": "product_collar_neckline_type",
    "领口装饰类型": "product_collar_neckline_decoration_type",
    "领型元类型": "product_collar_meta_type",
    "袖型": "product_sleeve_type",
    "装袖线类型": "product_sleeve_setting_line_type",
    "袖头类型": "product_cuff_type",
    "门襟类型": "product_placket_type",
    "垫肩类型": "product_shoulder_pad_type",
    "肩部覆盖类型": "product_shoulder_coverage_type",
    "腰带类型": "product_belt_type",
    "制品前衣长": "product_front_garment_length",
    "制品袖长": "product_sleeve_length",
    "制品前中心领深": "product_front_center_collar_depth",
    "制品裙长": "product_front_center_garment_length",
    "制品前中心腰长": "product_front_center_waist_to_hip_length",
    "装腰线类型": "product_waist_setting_line_type",
    "表面造型类型": "product_surface_ornament_type",
    "制品裤长": "product_garment_length",
    "制品立裆长": "product_front_rise_length",
    "裤脚类型": "product_hem_type",
    "制品筒高": "product_shaft_height",
    "制品鞋宽": "product_shoe_width",
    "制品头厚": "product_shoe_toe_thickness",
    "制品后帮高": "product_shoe_back_upper_height",
    "制品前外底高": "product_front_outsole_height",
    "条纹粗细": "product_stripe_thickness",
    "条纹方向": "product_stripe_direction",
    "格子形状": "product_plaid_shape",
    "格子大小": "product_plaid_size",
    "拼接方向": "product_patchwork_direction",
    "印花类型": "product_prints_type",
    "印花大小": "product_prints_size",
    "印花含义": "product_prints_meaning",
}
LISTS = {
    "覆盖部位": "product_coverage_area",
    "镂空造型部位": "product_cutout_areas",
    "立体装饰部位": "product_embellishment_areas",
}
MM = {
    "制品前衣长值": "product_front_garment_length_value",
    "制品肩宽值": "product_shoulder_width_value",
    "制品胸围线围值": "product_bust_girth_value",
    "制品袖长值": "product_sleeve_length_value",
    "制品裙长值": "product_front_center_garment_length_value",
    "制品腰围值": "product_waist_girth_value",
    "制品臀围值": "product_hip_girth_value",
    "制品裤长值": "product_garment_length_value",
    "制品立裆长值": "product_front_rise_length_value",
    "制品筒高值": "product_shaft_height_value",
    "制品鞋长值": "product_shoe_length_value",
    "制品跟高值": "product_heel_height_value",
    "制品后帮高值": "product_shoe_back_upper_height_value",
}


def _put(doc: dict, key: str, value: Any) -> None:
    if empty(value):
        return
    doc[key] = value


def surface_materials(rec: dict, clothes_class: str) -> List[dict]:
    if clothes_class == "Shoes" and not empty(rec.get("帮面材料")):
        return material_rows(rec.get("帮面材料"))
    mode = str(rec.get("面料组合方式") or "")
    if mode == "拼接":
        keys = ("主要面料", "次要面料")
    elif mode == "重叠":
        keys = ("外侧面料",)
    else:
        keys = ("面料",)
        if empty(rec.get("面料")) and not empty(rec.get("主要面料")):
            keys = ("主要面料", "次要面料")
    seen = set()
    rows = []
    for key in keys:
        for r in material_rows(rec.get(key)):
            dedupe = (r["material_name"], r["material_type"])
            if dedupe in seen:
                continue
            seen.add(dedupe)
            rows.append(r)
    return rows


def to_document(rec: dict, clothes_class: str) -> dict:
    doc: Dict[str, Any] = {
        "clothes_class": clothes_class,
        "search_index": SEARCH_INDEX.get(clothes_class, "top_index"),
    }
    _put(doc, "product_clothes_type", clothes_types(rec.get("元类型")))
    _put(doc, "name", None if empty(rec.get("名称")) else str(rec.get("名称")).strip())
    _put(doc, "product_brand", rec.get("品牌"))
    _put(doc, "product_num", rec.get("货号"))
    _put(doc, "product_current_price", price_of(rec.get("当前价格")))
    for zh, es in SCALAR.items():
        if zh in {"条纹粗细", "条纹方向", "格子形状", "格子大小", "拼接方向", "印花类型", "印花大小", "印花含义"}:
            continue
        _put(doc, es, None if empty(rec.get(zh)) else rec.get(zh) if not isinstance(rec.get(zh), str) else str(rec.get(zh)).strip())
    for zh, es in LISTS.items():
        val = tokens(rec.get(zh))
        _put(doc, es, val or None)
    _put(doc, "product_suitable_season", season_list(rec.get("适用季节")))
    _put(doc, "product_suitable_gender", gender_list(rec.get("适用性别")))
    ages = tokens(rec.get("适用年龄"))
    _put(doc, "product_suitable_age", ages or None)
    _put(doc, "product_surface_material_composition", surface_materials(rec, clothes_class) or None)
    if clothes_class == "Shoes":
        _put(doc, "product_outsole_material_composition", material_rows(rec.get("外底材料")) or None)
        _put(doc, "product_lining_material_composition", material_rows(rec.get("衬里材料")) or None)
    pattern = {
        "product_clothing_pattern_type": pattern_list(rec.get("花纹")),
    }
    for zh, es in (
        ("条纹粗细", "product_stripe_thickness"),
        ("条纹方向", "product_stripe_direction"),
        ("格子形状", "product_plaid_shape"),
        ("格子大小", "product_plaid_size"),
        ("拼接方向", "product_patchwork_direction"),
        ("印花类型", "product_prints_type"),
        ("印花大小", "product_prints_size"),
        ("印花含义", "product_prints_meaning"),
    ):
        if not empty(rec.get(zh)):
            pattern[es] = str(rec.get(zh)).strip() if isinstance(rec.get(zh), str) else rec.get(zh)
    colors = {
        "product_primary_color": hexes(rec.get("主体色")),
        "product_secondary_color": hexes(rec.get("辅助色")),
        "product_accent_color": hexes(rec.get("点缀色")),
        "product_clothing_pattern": pattern,
    }
    doc["product_color_combination"] = {k: v for k, v in colors.items() if not empty(v)}
    _put(doc, "product_basic_style", style_vec(rec.get("基础风格")))
    measures = {}
    for zh, es in MM.items():
        shoe_len = es == "product_shoe_length_value"
        shoe_h = es in {"product_heel_height_value", "product_shoe_back_upper_height_value"}
        mm = cm_to_mm(rec.get(zh), shoe_len=shoe_len, shoe_h=shoe_h)
        if mm is not None:
            measures[es] = mm
    proto = prototype_from(rec, clothes_class)
    if proto:
        doc["prototype_code"] = proto
    _nest(doc, rec, clothes_class, measures)
    return doc


def _nest(doc: dict, rec: dict, clothes_class: str, measures: dict) -> None:
    if clothes_class == "Dress":
        inner_top = {k: doc.pop(k) for k in TOP_STRUCT if k in doc}
        inner_top["product_cutting_pattern"] = doc.get("product_cutting_pattern")
        if not empty(rec.get("上身版型")):
            inner_top["product_cutting_pattern"] = str(rec.get("上身版型")).strip()
        if not empty(rec.get("上身制品轮廓")):
            inner_top["product_silhouette"] = str(rec.get("上身制品轮廓")).strip()
        elif doc.get("product_silhouette"):
            inner_top["product_silhouette"] = doc.get("product_silhouette")
        for k in (
            "product_front_garment_length_value",
            "product_shoulder_width_value",
            "product_bust_girth_value",
            "product_sleeve_length_value",
        ):
            if k in measures:
                inner_top[k] = measures[k]
        inner_skirt = {
            "product_waist_setting_line_type": None if empty(rec.get("装腰线类型")) else str(rec.get("装腰线类型")).strip(),
            "product_belt_type": None if empty(rec.get("腰带类型")) else str(rec.get("腰带类型")).strip(),
            "product_surface_ornament_type": None if empty(rec.get("表面造型类型")) else str(rec.get("表面造型类型")).strip(),
            "product_front_center_garment_length": None if empty(rec.get("制品裙长")) else str(rec.get("制品裙长")).strip(),
            "product_front_center_waist_to_hip_length": None if empty(rec.get("制品前中心腰长")) else str(rec.get("制品前中心腰长")).strip(),
            "product_cutting_pattern": str(rec.get("下身版型") or rec.get("版型") or "").strip() or None,
            "product_silhouette": str(rec.get("下身制品轮廓") or "").strip() or None,
        }
        for k in (
            "product_front_center_garment_length_value",
            "product_waist_girth_value",
            "product_hip_girth_value",
        ):
            if k in measures:
                inner_skirt[k] = measures[k]
        doc["inner_top"] = {k: v for k, v in inner_top.items() if not empty(v)}
        doc["inner_skirt"] = {k: v for k, v in inner_skirt.items() if not empty(v)}
        return
    if clothes_class in {"Jumpsuit", "Tights"}:
        inner_key = "inner_trousers"
        if clothes_class == "Jumpsuit":
            inner_top = {k: doc.pop(k) for k in TOP_STRUCT if k in doc}
            if not empty(rec.get("上身版型")):
                inner_top["product_cutting_pattern"] = str(rec.get("上身版型")).strip()
            for k in (
                "product_front_garment_length_value",
                "product_shoulder_width_value",
                "product_bust_girth_value",
                "product_sleeve_length_value",
            ):
                if k in measures:
                    inner_top[k] = measures[k]
            doc["inner_top"] = {k: v for k, v in inner_top.items() if not empty(v)}
        bottom = {
            "product_waist_setting_line_type": None if empty(rec.get("装腰线类型")) else str(rec.get("装腰线类型")).strip(),
            "product_belt_type": None if empty(rec.get("腰带类型")) else str(rec.get("腰带类型")).strip(),
            "product_hem_type": None if empty(rec.get("裤脚类型")) else str(rec.get("裤脚类型")).strip(),
            "product_garment_length": None if empty(rec.get("制品裤长")) else str(rec.get("制品裤长")).strip(),
            "product_front_rise_length": None if empty(rec.get("制品立裆长")) else str(rec.get("制品立裆长")).strip(),
            "product_front_center_waist_to_hip_length": None if empty(rec.get("制品前中心腰长")) else str(rec.get("制品前中心腰长")).strip(),
        }
        for k in (
            "product_garment_length_value",
            "product_waist_girth_value",
            "product_hip_girth_value",
            "product_front_rise_length_value",
        ):
            if k in measures:
                bottom[k] = measures[k]
        doc[inner_key] = {k: v for k, v in bottom.items() if not empty(v)}
        for k in list(measures):
            if k in doc and clothes_class == "Jumpsuit":
                doc.pop(k, None)
        return
    for k, v in measures.items():
        doc[k] = v


def _size_key(v: Any) -> str:
    s = str(v or "").strip().upper().replace(" ", "")
    return re.sub(r"码$", "", s)


def _shop_brand(brand: Optional[str]) -> bool:
    return bool(brand) and any(w in brand for w in _SHOP_BRAND)


def read_params(tiles: List[Path], model: str, size: str = "") -> dict:
    system = "你只抄商品参数区和尺码表。看不清填 NoValue。只输出一个 JSON。"
    size_note = f"已选尺码是 {size}。size_chart 只抄这一档，不要抄相邻尺码。" if size and size not in {"NoValue", "未知"} else "尺码没选中就不要猜一档。"
    context = (
        "输出 {\"records\":{\"品牌\":\"参数表里的品牌，不要店铺名\",\"货号\":\"\",\"适用季节\":[],"
        "\"面料\":\"成分原文，保留每种纤维的百分比\"},\"size_chart\":{\"size\":\"已选尺码\",\"unit\":\"cm\"}}。"
        f"{size_note} 适用季节不要抄上市年份。尺码表列名用表头原文，袖长和袖口分开。没有参数的图段把字段留 NoValue。"
    )
    parts = []
    groups = chunk(tiles, TILE_BATCH)
    for i, group in enumerate(groups, 1):
        print(f"  参数 {i}/{len(groups)}", file=sys.stderr)
        parts.append(_vl(system, context, group, model))
    return merge_parts(parts)


def overlay_params(rec: dict, params: dict, identity: Optional[dict] = None) -> None:
    """参数表只在第一遍没通过检查时才覆盖。"""
    identity = identity or {}
    brand = brand_of(params.get("品牌"))
    current = brand_of(rec.get("品牌"))
    ident = brand_of(identity.get("brand"))
    if brand and brand != "无品牌/无注册商标" and not _shop_brand(brand):
        if empty(current) or current == "无品牌/无注册商标" or (ident and brand == ident):
            rec["品牌"] = brand
    num = params.get("货号")
    if not empty(num) and str(num).strip() not in {"N/A", "无"} and (empty(rec.get("货号")) or rec.get("货号") == "N/A"):
        rec["货号"] = str(num).strip()
    new_rows = material_rows(params.get("面料"))
    old_rows = material_rows(rec.get("面料"))
    new_sum = sum(float(r.get("percent") or 0) for r in new_rows)
    old_sum = sum(float(r.get("percent") or 0) for r in old_rows)
    if new_rows and len(new_rows) >= len(old_rows) and abs(new_sum - 100) <= 1.5:
        if len(new_rows) > len(old_rows) or abs(old_sum - 100) > 1.5:
            rec["面料"] = params.get("面料")
            if empty(rec.get("面料组合方式")):
                rec["面料组合方式"] = "单一"
    season_raw = params.get("适用季节")
    if season_list(season_raw) and not re.search(r"20\d{2}", json.dumps(season_raw, ensure_ascii=False)):
        cur_blob = json.dumps(rec.get("适用季节"), ensure_ascii=False)
        if empty(rec.get("适用季节")) or re.search(r"20\d{2}", cur_blob):
            rec["适用季节"] = season_raw
    chart = params.get("size_chart") if isinstance(params.get("size_chart"), dict) else None
    sku = identity.get("main_sku") if isinstance(identity.get("main_sku"), dict) else {}
    selected = _size_key(sku.get("size") or rec.get("尺码"))
    if (
        chart
        and selected
        and selected not in {"NOVALUE", "未知"}
        and _size_key(chart.get("size")) == selected
        and sum(1 for v in chart.values() if parse_measure(v) is not None) >= 2
    ):
        rec["size_chart"] = chart


def load_prompt(clothes_class: str) -> str:
    name = CLASS_PROMPT.get(clothes_class, "TopPrompt.full.md")
    path = PROMPTS / name
    if not path.is_file():
        raise FileNotFoundError(f"缺少提示文件 prompts/{name}")
    return path.read_text(encoding="utf-8") + "\n" + PAGE_RULES


def chunk(items: List[Path], n: int) -> List[List[Path]]:
    n = max(1, n)
    return [items[i : i + n] for i in range(0, len(items), n)]


def extract_image(image: Path, clothes_class: Optional[str], model: str, tiles_dir: Path) -> dict:
    tiles = slice_page(image, tiles_dir)
    print(f"切片 {len(tiles)} 张，自 {image.name}", file=sys.stderr)
    identity = _vl(
        "你只根据商品页顶部识别主 SKU，只输出 JSON。",
        "只输出 JSON：{\"title\":\"商品标题\",\"brand\":\"品牌或无品牌/无注册商标\",\"price\":\"价格数字\","
        "\"main_sku\":{\"color_name\":\"已选颜色名\",\"size\":\"已选尺码或NoValue\",\"visual\":\"主图衣服一句话\"},"
        "\"other_skus\":[\"其它可售颜色名\"]}。"
        "「根据购买习惯推荐」不是已选尺码。失效色块不要列入。",
        tiles[:2],
        model,
    )
    title = str(identity.get("title") or image.stem)
    cls = clothes_class or class_from_title(title)
    system = load_prompt(cls)
    sku = identity.get("main_sku") if isinstance(identity.get("main_sku"), dict) else {}
    parts = []
    groups = chunk(tiles, TILE_BATCH)
    for i, group in enumerate(groups, 1):
        context = (
            f"商品标题：{title}\n衣种：{cls}\n"
            f"主SKU颜色：{sku.get('color_name') or '未知'}；已选尺码：{sku.get('size') or '未知'}；"
            f"外观：{sku.get('visual') or ''}\n"
            f"这是长图从上到下的第 {i}/{len(groups)} 段。\n"
            "请输出 {\"records\":{与提示契约相同的中文键},\"size_chart\":{\"size\":\"试穿或已选尺码\",\"unit\":\"cm\","
            "以及表头原文列},\"prototype_code\":{\"height\":号厘米,\"girth\":型厘米,\"body_type\":\"A型\",\"is_inferred\":false}}。"
            "本段没有的信息填 NoValue，不要猜别的段才有的尺码数字。"
        )
        print(f"  段 {i}/{len(groups)}", file=sys.stderr)
        parts.append(_vl(system, context, group, model))
    rec = merge_parts(parts)
    selected = ""
    if isinstance(identity, dict) and isinstance(identity.get("main_sku"), dict):
        selected = str(identity["main_sku"].get("size") or "")
    params = read_params(tiles, model, selected)
    overlay_params(rec, params, identity if isinstance(identity, dict) else {})
    rec = postprocess(rec, identity if isinstance(identity, dict) else {}, cls)
    doc = to_document(rec, cls)
    return {"kind": "catalog", "clothes_class": cls, "document": doc}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="从商品页长图抽取目录 JSON")
    ap.add_argument("--image", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--class", dest="clothes_class", default="", help="Top/Skirt/Dress/Trousers/Jumpsuit/Shoes/Socks/Tights")
    ap.add_argument("--model", default=os.getenv("LOOK_VL_MODEL") or os.getenv("QWEN_VL_MODEL") or "qwen3-vl-plus")
    ap.add_argument("--tiles-dir", type=Path, default=None)
    args = ap.parse_args(argv)
    if not args.image.is_file():
        print(f"找不到图片：{args.image}", file=sys.stderr)
        return 2
    tiles_dir = args.tiles_dir or args.out.with_suffix("").parent / (args.out.stem + "_tiles")
    try:
        result = extract_image(args.image, args.clothes_class.strip() or None, args.model, tiles_dir)
    except Exception as e:  # noqa: BLE001
        print(f"抽取失败：{e}", file=sys.stderr)
        return 2
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result["document"], ensure_ascii=False, indent=2), encoding="utf-8")
    print(args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
