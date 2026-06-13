# Reference example

OKF's own sample bundles are the best ground truth for what real frontmatter
and structure look like. The canonical **GA4 bundle** lives in Google's
repository under the Apache-2.0 license, so it is **not vendored here** — fetch
it on demand:

```bash
./examples/fetch-reference-bundle.sh   # -> examples/ga4-official/
```

Source: https://github.com/GoogleCloudPlatform/knowledge-catalog/tree/main/okf/bundles/ga4

## What to notice in that bundle

- **Every concept carries all four required fields** — `type`, `title`,
  `description`, `timestamp` — confirming the reference implementation's
  stricter rule (not the prose spec's "only `type`"). All concepts there pass
  this tool's `validate`.
- **Tags** are emitted as a YAML block list (`- tag`), `timestamp` as a quoted
  ISO 8601 string with offset. Both are valid; this tool emits inline
  `[a, b]` tags and a `Z`-suffixed timestamp — also valid OKF.
- **Layout is type-organised** (`tables/`, `datasets/`, `references/metrics/…`)
  with an `index.md` per directory. This tool instead produces a **flat**
  bundle by design. Both conform — OKF places no requirement on directory
  layout.

## Validate any bundle

```bash
python3 scripts/okf_convert.py validate --bundle examples/ga4-official
```
