**English** | [简体中文](README.zh-CN.md)

# look-to-closet

An agent skill that turns outfit photos and product-page screenshots into structured garment, outfit-strategy and colour-palette JSON for the **Outfit Atlas** site (`https://<SITE_DOMAIN>`), validates every field against the site's published value lists, and submits the result to the site's review queue.

## What it does

1. **Image pre-check**: single item or single person, clear subject, jpg/png/webp, ≤5 MB, at most 3 images per submission.
2. **Parse** with a vision-language model you choose, or draft with `scripts/catalog_extract.py`. The draft is not the answer: the agent reviews it against the principles in `SKILL.md` and the allowed values.
3. **Validate** with `scripts/validate.py` against `schema/public_fields.json`. Results: *pass*, *fixable* (with suggested fixes), or *reject*.
4. **Submit** with `scripts/submit.py` using your personal submission token. Submissions go to a review queue, never straight to the live catalogue.

The agent-facing instructions are in [SKILL.md](SKILL.md) (Chinese). Field names and allowed values are Chinese and must be used verbatim.

## Requirements

- Python 3.9+ (the validator and submitter use the standard library only).
- Product-page extraction also needs `pillow` and `dashscope` (`pip install pillow dashscope`).
- **Your own** model API key in an environment variable (for example `DASHSCOPE_API_KEY`). This repository ships no keys and never asks for one in files.
- `ATLAS_API=https://<SITE_DOMAIN>/api` and `ATLAS_PAT=<token>`. Create the token on the site's *接入方式* (Access) page after signing in; it can only submit and can be revoked at any time.

## Quick start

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

## Units

| Field | Unit |
|---|---|
| `price` | yuan (2 decimals). The site stores fen in its cloud table and yuan in search; you always submit yuan. |
| `*_value` lengths | millimetres (cm × 10) |
| colours | standard colour hex `#RRGGBB` from `schema/public_fields.json` |

## Layout

```
SKILL.md                  agent instructions
schema/public_fields.json fields and allowed values (also available as POST /api/schema.public)
examples/                 pass / fixable / reject JSON samples
examples/images/          synthetic demo images (no real people, phones or accounts)
prompts/                  per-class extraction prompts
schema/prototype_sizes.json  garment size-code table
scripts/catalog_extract.py  slice a long product page and write a catalogue JSON
scripts/score_catalog.py  compare two catalogue JSON files
scripts/score_strategy.py check outfit-strategy wording before submit
scripts/validate.py       offline validator for the site submission schema
scripts/submit.py         submit to the review queue
scripts/scan_secrets.py   pre-publish secret scan
tests/                    unittest for the validator, catalogue rules and examples
```

## Tests

```bash
python -m unittest discover -s tests
```

## License

[MIT](LICENSE)
