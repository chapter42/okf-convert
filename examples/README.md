# Reference example: official `ga4` OKF bundle

`ga4-official/` is the **canonical GA4 bundle** from the upstream OKF
repository (`bundles/ga4`), minus the generated `viz.html` consumer artifact.
It is not checked in here; fetch it with `./fetch-reference-bundle.sh`. Use it
as the ground-truth for what real OKF frontmatter and structure look like —
and to compare this skill's output against.

Source: https://github.com/open-knowledge-format/open-knowledge-format/tree/main/bundles/ga4

This is an **OKF v0.3** bundle. Its root `index.md` declares
`okf_version: "0.3"` with a `title` and a `description`.

## What to notice

- **A concept needs only `type`** (OKF v0.3 §3.2, §4.1). These concepts also
  carry `title`, `description`, and `tags`, which is good practice.
- **Layout is type-organised** (`tables/`, `datasets/`, `references/metrics/…`)
  with an `index.md` per directory, and only the root one has frontmatter.
  This skill instead produces a **flat** bundle by design, with tags as the
  navigation axis. Both conform — OKF places no requirement on directory
  layout.
- **Links are file-relative** (`../tables/events_.md`). This skill writes
  `/slug.md`, which resolves from the bundle root. v0.3 accepts both forms and
  recommends neither (§6).
- `references/metrics/*.md` show how small, single-purpose concepts (one metric
  each) are modelled and cross-linked.

## Validate it yourself

```bash
python3 ../scripts/okf_convert.py validate --bundle ga4-official
```

`validate` walks the whole tree, so the nested layout is covered.
