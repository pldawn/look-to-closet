[English](README.md) | **简体中文**

# look-to-closet

一个 agent skill：把穿搭照片、商品页截图解析成 **衣橱图鉴**（`https://<SITE_DOMAIN>`）可收录的服装、穿搭策略、配色 JSON，按站点公开的有效值逐字段校验，再提交到站点的待审核区。

## 做什么

1. **图片预检**：单品或单人、主体清晰、jpg/png/webp、≤5 MB，每次最多 3 张。
2. **解析**：用你自己的多模态模型，或用 `scripts/catalog_extract.py` 切长图并出草稿。草稿要由 agent 按 SKILL 里的原则再复核，脚本不是终稿。
3. **校验**：`scripts/validate.py` 对照 `schema/public_fields.json`，结果是「合格 / 可修（附建议）/ 拒收」。
4. **提交**：`scripts/submit.py` 用个人提交令牌提交；只进待审核区，不会直接上线。

给 agent 的完整说明在 [SKILL.md](SKILL.md)。字段名和取值是中文，原样使用。

## 需要

- Python 3.9+（校验和提交只用标准库）。
- 抽取商品页还需要 `pillow` 和 `dashscope`（`pip install pillow dashscope`）。
- **你自己的**模型 key，放在环境变量（如 `DASHSCOPE_API_KEY`）。本仓库不带任何 key，也不会让你把 key 写进文件。
- `ATLAS_API=https://<SITE_DOMAIN>/api`、`ATLAS_PAT=<令牌>`。令牌在站点「接入方式」页登录后生成，只能提交，可随时吊销。

## 快速开始

```bash
git clone https://github.com/pldawn/look-to-closet
cd look-to-closet
python scripts/validate.py examples/garment-pass.json
pip install pillow dashscope
python scripts/catalog_extract.py --image page.jpg --out garment.json
export ATLAS_API=https://<SITE_DOMAIN>/api
export ATLAS_PAT=atlas_pat_xxx
python scripts/submit.py --kind garment --json examples/garment-pass.json --dry-run
```

## 单位

| 字段 | 单位 |
|---|---|
| `price` | 元（两位小数）。站点云表存分、检索库存元；提交一律写元。 |
| `*_value` 长度 | 毫米（厘米 × 10） |
| 颜色 | `schema/public_fields.json` 里的标准色 hex `#RRGGBB` |

## 目录

```
SKILL.md                  给 agent 的说明
schema/public_fields.json 字段与有效值（也可 POST /api/schema.public 获取）
examples/                 合格 / 可修 / 拒收示例 JSON
examples/images/          程序画的演示图（不含真实人物、手机号、账号）
prompts/                  各品类抽取提示
schema/prototype_sizes.json  号型对照表
scripts/catalog_extract.py  切开商品长图并写出目录 JSON
scripts/score_catalog.py  对照两份目录 JSON
scripts/score_strategy.py 检查策略穿法是否达到入库质量
scripts/validate.py       站点提交用的离线校验
scripts/submit.py         提交到待审核区
scripts/scan_secrets.py   发布前密钥扫描
tests/                    校验器、目录规则与示例的单测
```

## 测试

```bash
python -m unittest discover -s tests
```

## 许可

[MIT](LICENSE)
