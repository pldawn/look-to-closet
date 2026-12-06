# 示例 / Examples

所有图片都是程序画的演示图（角上标「演示图 DEMO」），不含真实人物、手机号、头像或账号信息。
All images are synthetic demo drawings marked "DEMO"; they contain no real people, phone numbers, avatars or accounts.

| 图片 | 对应 JSON | 预期结果 | 说明 |
|---|---|---|---|
| `images/garment-flatlay.png` | `garment-pass.json` 第 1 件 | 合格 | 单品平铺，主体清晰 |
| `images/look-full-body.png` | `strategy-pass.json` | 合格 | 单人整身。策略 JSON 写穿法，不逐件列商品 |
| `images/fixable-knit.png` | `garment-fixable.json` | 可修 | 季节、颜色 hex 大小写、非标准色、小数位、袖长与厘米不符，都能按建议改 |
| `images/reject-collage.png` | `garment-reject.json` | 拒收 | 九宫格拼图 + 大字水印，图片预检就该拒；JSON 里还有自造词、超范围数值、未知字段 |
| — | `palette-pass.json` | 合格 | 配色 3 个标准色 |

```bash
python scripts/validate.py examples/garment-fixable.json --fix out.fixed.json
python scripts/submit.py --kind garment --json examples/garment-pass.json --image examples/images/garment-flatlay.png --dry-run
```
