# Reference example: official `ga4` OKF bundle

`ga4-official/` is the **canonical GA4 bundle** copied verbatim from Google's
repo (`okf/bundles/ga4`), minus the generated `viz.html` consumer artifact.
Use it as the ground-truth for what real OKF frontmatter and structure look
like — and to compare this skill's output against.

Source: https://github.com/GoogleCloudPlatform/knowledge-catalog/tree/main/okf/bundles/ga4

This is a **v0.1-form** bundle: concepts use `timestamp` (superseded by
`generated` in v0.2) and cite via a body `# Citations` list (superseded by the
`sources` frontmatter). It is fully consumable under v0.2's backward
compatibility, and remains an accurate ground-truth for real OKF frontmatter
and structure.

## What to notice

- **Conformance needs only `type`** (OKF v0.2 §11). These concepts also carry
  `title`, `description`, and `timestamp`, which is good practice — but under
  v0.2 those are recommended, not required. All concepts here pass this skill's
  `validate` (which checks `type`), and would still pass with only a `type`.
- **Tags** are emitted as a YAML block list (`- tag`), `timestamp` as a quoted
  ISO 8601 string with offset (`'2026-05-28T22:53:05+00:00'`). Both are valid;
  this skill emits inline `[a, b]` tags and records provenance as
  `generated: { by, at }` — also valid OKF.
- **Layout is type-organised** (`tables/`, `datasets/`, `references/metrics/…`)
  with an `index.md` per directory. This skill instead produces a **flat**
  bundle by design (your choice). Both conform — OKF places no requirement on
  directory layout.
- `references/metrics/*.md` show how small, single-purpose concepts (one metric
  each) are modelled and cross-linked.

## Validate it yourself

```bash
# flat top-level check (this skill's normal mode):
python3 ../scripts/okf_convert.py validate --bundle ga4-official
# note: ga4-official is nested, so the recursive check in the skill's tests
# is what fully covers it.
```
