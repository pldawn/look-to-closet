---
name: look-to-closet
description: >-
  把穿搭图或商品页截图解析成「衣橱图鉴」站可收录的服装 / 穿搭策略 / 配色 JSON：图片预检、视觉模型解析、
  肩型领型袖型对应检查、有效值校验，最后用个人提交令牌提交到站点待审核区。用户给出服装照片、商品页长截图、
  穿搭截图，或说「解析这件衣服」「生成待入库 JSON」「提交到衣橱图鉴」时使用。
---

# look-to-closet（公开版）

把一张或几张图片变成 [衣橱图鉴](https://<SITE_DOMAIN>) 能收录的结构化内容。你（agent）负责解析和校验，站点负责二次校验和人工审核；审核通过的内容会出现在提交者的「已上传内容」里。

> English summary: see [README.md](README.md). This file is the agent-facing instruction set (Chinese).

## 0. 开工前

1. 回复用户用他的语言；本文件的字段名、取值都是中文，**原样使用，不要翻译**。
2. 只用**使用者自己的**模型 key。key 放在环境变量里（例如 `DASHSCOPE_API_KEY`），不要写进文件、提示词、提交内容或日志。本仓库不提供任何 key。
3. 准备两个环境变量：`ATLAS_API=https://<SITE_DOMAIN>/api`、`ATLAS_PAT=<个人提交令牌>`。令牌在站点「接入方式」页登录后生成，只有提交权限，可随时吊销。
4. 字段和有效值以 `schema/public_fields.json` 为准；联网时可用 `POST $ATLAS_API/schema.public` 取最新版覆盖它。
5. **不编造**：图上没有的尺寸、品牌、货号、价格、年龄段，一律留空（`null`）。空着比猜对网站更有用。

## 1. 图片预检

收下的图先过一遍，不合格的直接告诉用户原因，不进入解析：

| 合格 | 拒收 |
|---|---|
| 单品平铺、挂拍、单人整身或半身，主体清晰 | 多人九宫格拼图、截图套截图 |
| 商品页长截图（标题、选中颜色、参数、尺码表能看清） | 大字水印盖住衣服、严重模糊 |
| jpg / png / webp。交给**站点**的单张 ≤5 MB | 整页长图压成一张小图再送模型（字会糊，尺码会丢） |
| | 含他人可识别隐私信息（手机号、住址、订单号等）且无法裁掉 |

一次**提交到站点**最多 3 张图。商品页长图不要整页压缩：用第 2.0 节的脚本在本地切开，每次最多 4 段送给视觉模型。切开是抽取，不是提交。一张图里有多套穿搭时，按套拆开，每套单独描述。

## 2. 解析

建议模型（同级多模态模型也可以，但结果必须过第 4 步校验）：

| 用途 | 模型 |
|---|---|
| 主解析（看图出字段） | `qwen3-vl-plus` |
| 颜色 / 花纹没看清时只重判这几个字段 | `qwen3.8-max` |

`qwen3-vl-flash` 在有些账号上不存在。默认用 `qwen3-vl-plus`，不要因为 flash 失败就改去整页压缩。

商品页走第 2.0 节，提示词在 `prompts/`，取值以提示词里的枚举为准。站点待审核区的精简字段才用 `schema/public_fields.json`。

### 2.0 商品页长图（目录 JSON）

淘宝一类的商品页经常高过一万像素，而且往往超过 5 MB。整页缩进 4096 像素后，标题、色块和尺码表都读不准。用脚本切开再抽取：

```bash
pip install pillow dashscope
export DASHSCOPE_API_KEY=sk-你的密钥
python scripts/catalog_extract.py --image page.jpg --out garment.json
python scripts/catalog_extract.py --image page.jpg --out garment.json --class Top
```

`--class` 可省略，脚本按标题判断 Top / Skirt / Dress / Trousers / Jumpsuit / Shoes / Socks / Tights。key 只放环境变量，不要写进文件。

`garment.json` 是目录文档，字段和入库用的文档同形，比站点精简 schema 多这些（都要保留，不要为了通过 `validate.py` 删掉）：

- 品类含袜子、连裤袜。元类型是数组，候选里的「父类 > 子类」要拆成两项，例如「休闲裤 > 牛仔裤」。
- 性别是数组，页面男女都有就两项都留。
- 季节可以是「深秋季」「深冬季」，不要收成「春秋季」。
- 领口（圆领、V 领）和领型（衬衫领、翻领）分开。肩部覆盖、垫肩要填。
- 衣长、肩宽、胸围、袖长、裙长、裤长、筒高、鞋长、跟高都是毫米。尺码表是厘米时 ×10。只取**当前选中尺码**那一行。表上同时有「袖长」和「袖口」时，袖长只用袖长那一列。
- 面料写纤维名、织物类型和百分比，不要收成「棉 / 化学纤维」五个大类。
- 颜色写页面上的 `#rrggbb`，**不要**就近吸到标准色表。`validate.py --fix` 会改颜色，目录结果不要用它来改色。
- 页面没写年龄、又不是童装时，记「青年」和「中青年」。没有品牌记「无品牌/无注册商标」，不要写店铺名或 `other`。没有货号记 `N/A`。
- 鞋码写成「36码」。

对照两份目录 JSON（你自己有上一份结果时）看复现了多少：

```bash
python scripts/score_catalog.py garment.json previous.json
```

分母是对照文件里有值的叶子。数值允许 5% 或 10 毫米，价格允许 0.05 元，名称按改写后的相似度，基础风格 15 维平均绝对误差不超过 0.30 算一项。上市时间年份相同且月份或季节相同（9 月对得上秋季）算同一项。颜色允许 RGB 距离 36 以内。设计主题、适用功能和印花含义相似度达到 0.72 算同一项。尼龙与锦纶、涤纶与聚酯纤维、氨纶与聚氨酯弹性纤维视为同一种纤维。页面只写「秋季」时记成「深秋季」。下划线开头的内部字段不参与。

要提交到站点时，再从目录 JSON 里抽出 `schema/public_fields.json` 有的字段，走第 4 步。站点 schema 目前比目录窄，提交格式以站点为准；抽取结果以目录 JSON 为准。

### 2.1 服装（kind = garment）口径

- **品类** `clothes_class`：Top / Skirt / Dress / Trousers / Jumpsuit / Shoes。套装按部位拆成多件（上衣一件、下装一件）。连衣裙不要再拆出一条不存在的裤子。
- **元类型** `product_clothes_type`：按品类取 `values_by_class` 里的值。截图上看起来像什么只是线索，商品页写明的类型优先。
- **名称** `name`：品牌（有才写）+ 主色 + 关键结构 + 品类，例如「深蓝色长袖条纹衬衫」。不要年份、新款、百搭、显瘦这类词；不要把尺码表袖长和标题袖长叠成「短袖七分袖」。
- **品牌** `product_brand`：只来自商品参数或标题里写明的值。没有就留空，不要用店铺名补，不要写 `other`。
- **主色**：看选中的颜色色块和主图，不看标题里的颜色词。腰带、包、鞋的颜色不算进这件衣服。颜色一律写标准色 hex（`#RRGGBB` 大写），中文色名只是展示。
- **季节** `product_suitable_season`：只能用「春秋季」「夏季」「冬季」。「春季」「秋季」写春秋季；「四季通用」写三个都选；「秋冬」按页面意思拆，拿不准就留空并告诉用户。
- **价格** `price`：单位**元**，两位小数。看不到价格就留空。
- **长度类数值**（`*_value`）：单位**毫米**。商品页尺码表是厘米时 ×10。只用尺码表里**当前选中尺码**的成衣尺寸；身高体重推荐表、买家档案、模特身材都不是成衣尺寸，不能用来填。
- **袖长**：有厘米时按厘米定枚举，以厘米为准：

  | 厘米 | 袖长 |
  |---|---|
  | 0–8 | 无袖 |
  | 8–33 | 短袖 |
  | 33–42 | 五分袖 |
  | 42–53 | 七分袖 |
  | 53–64 | 长袖 |
  | 64–72 | 遮手袖 |
  | 72 以上 | 过长袖 |

### 2.2 肩型、领型、袖型要一起看（上衣、连衣裙、连体裤）

- 圆领、V 领、方领、船领这类是领口，不是 `product_collar_type`（领型）。领型只取列表里的值。
- 无袖写在袖长上；袖型是直筒袖、泡泡袖这类。
- 有袖的常规上衣（T恤、卫衣、衬衫、夹克、毛衣、羽绒服、西服、风衣、针织衫、大衣等）不会是吊带或无肩。模型给出这种组合时，是肩型判断错了，领和袖留着，不要一律改成无领无袖。
- 只有名称或页面写明吊带、抹胸、挂脖、裹胸、无肩带，才按吊带 / 无肩处理。

### 2.3 穿搭策略（kind = strategy）与配色（kind = palette）

- 策略写**一类穿法**：骨架是什么、哪层可换、颜色范围。不点名品牌、货号、具体商品，不写「第一套穿 A」。`items` 里每件按 garment 字段填。
- 配色给 3–6 个标准色 hex，可选配色类型、季节、风格标签。

## 3. 生成待入库 JSON

格式（一份文件一个 kind）：

```json
{
  "kind": "garment",
  "items": [
    {
      "clothes_class": "Top",
      "product_clothes_type": "衬衫",
      "name": "深蓝色长袖条纹衬衫",
      "product_suitable_season": ["春秋季"],
      "product_suitable_gender": "女",
      "product_suitable_age": ["青年"],
      "product_primary_color_standard": "#234053",
      "product_clothing_pattern_type": "条纹花纹",
      "product_sleeve_length": "长袖",
      "product_sleeve_length_value": 580,
      "price": 129.9,
      "image_index": 0
    }
  ]
}
```

`image_index` 指向提交时 `--image` 的第几张（从 0 开始），可省略。完整例子见 `examples/`，对应的演示图在 `examples/images/`（合格的平铺图与整身图、可修示例、拒收的九宫格水印图），对照表见 `examples/README.md`。

## 4. 有效值校验（必须做）

```bash
python scripts/validate.py out.json
python scripts/validate.py out.json --fix out.fixed.json   # 可修项按建议改好另存
```

结果分三档：

- **合格**：全部字段在取值内、数值在范围内。可以提交。
- **可修**：只有能确定的小问题（季节写成「秋季」、hex 小写、非标准 hex 可就近映射、袖长枚举和厘米不符等）。用 `--fix` 生成修正版，**把改动告诉用户**，用户同意后再提交。
- **拒收**：自造词、品类和字段不匹配、数值超范围、必填缺失等。回到第 2 步重判，或者留空；不要为了通过校验去编值。

站点会用同一套规则再校验一次，不合格整单拒收。

## 5. 提交

```bash
export ATLAS_API=https://<SITE_DOMAIN>/api
export ATLAS_PAT=atlas_pat_xxx
python scripts/submit.py --kind garment --json out.json --image look.jpg --dry-run   # 先看要发什么
python scripts/submit.py --kind garment --json out.json --image look.jpg
```

- 提交只进入站点待审核区，不会直接上线。单次最多 3 张图、单张 ≤5 MB；每个令牌每天最多 100 次提交、50 张图。
- 返回 `id` 和 `status: pending`。之后在站点「已上传内容」里看审核状态（待审核 / 未通过 + 原因 / 已导入）。
- 返回 401：令牌无效、过期或被吊销，请用户到「接入方式」页重新生成。返回 422：按 `errors` 修正后再交。

## 6. 发布前自检（维护者）

```bash
python scripts/scan_secrets.py .
```

扫描 key、口令、私钥、内网地址、手机号、环境 id 等。有命中不要推送。
