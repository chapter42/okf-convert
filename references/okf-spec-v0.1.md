# Open Knowledge Format (OKF) v0.1 — condensed reference

Source: Google Cloud blog "How the Open Knowledge Format can improve data sharing"
and the spec at https://github.com/GoogleCloudPlatform/knowledge-catalog/tree/main/okf
(SPEC.md). This is a working summary for the converter — consult the upstream
SPEC.md when a detail is ambiguous.

## What OKF is

A vendor-neutral, human- and agent-friendly way to represent knowledge as a
**directory of Markdown files with YAML frontmatter**. No runtime, no SDK, no
compression scheme. A bundle is shippable as a tarball, a git repo, or a plain
folder.

## Bundle structure

- A **bundle** is a directory tree of `.md` files.
- Every non-reserved `.md` file is a **concept document**.
- Concepts link to each other with ordinary Markdown links, forming a graph
  that is richer than the folder hierarchy alone.

### Reserved filenames

- `index.md` — optional, one per directory; supports progressive disclosure as
  an agent navigates. Typically a grouped listing of the concepts beside it.
- `log.md` — optional; chronological change history, **newest first**, ISO 8601
  dates.

These reserved files are NOT concept documents and do NOT require a `type`.

## Frontmatter

### Required (every concept document)

- `type` — a short, non-empty string naming the kind of concept. Free-form, not
  registered centrally. Examples: `BigQuery Table`, `Dataset`, `Metric`,
  `Playbook`, `Runbook`, `API Endpoint`, `Reference Doc`, `Article`.

### Recommended

- `title` — human-readable display name.
- `description` — single-sentence summary.
- `resource` — URI/URL identifying the underlying asset (for a scraped page,
  this is the source URL; for a DB table, the console link).
- `tags` — list of categorization strings.
- `timestamp` — ISO 8601 last-modified datetime (e.g. `2026-05-28T14:30:00Z`).

Producers MAY add custom keys. Consumers MUST preserve unknown fields.

## Cross-linking

- Two link forms: **bundle-relative absolute** (starts with `/`, e.g.
  `/customers.md`) and **relative** (e.g. `customers.md`).
- Links assert a relationship without typing it.
- Consumers MUST tolerate broken links.

## Citations

External sources are listed under a `# Citations` heading with numbered
references.

## Conformance

The prose spec says a conformant bundle:
- has parseable YAML frontmatter in every non-reserved `.md` file, and
- a non-empty `type` in each.

Consumers MUST NOT reject a bundle for missing optional fields or unknown
`type` values.

### IMPORTANT: the reference implementation is stricter than the prose

The official producer's validator
(`okf/src/enrichment_agent/bundle/document.py` → `OKFDocument.validate()`)
raises `OKFDocumentError` unless **all four** of these are present and non-empty:

    type, title, description, timestamp

The repo's own sample bundles (`okf/bundles/ga4`, `stackoverflow`,
`crypto_bitcoin`) all carry these four fields. So although the prose only
mandates `type`, a bundle that omits `title` / `description` / `timestamp`
will be rejected by Google's own tooling. **This converter validates against
the stricter 4-field rule** and guarantees all four — deriving `title` and
`timestamp` deterministically and falling back to the body's first sentence
for `description` when no LLM enrichment is supplied.

Note also: the official bundles organise concepts into type-named subfolders
(`tables/`, `datasets/`, `references/`). This converter instead produces a
**flat** bundle by design — equally valid OKF, since the spec places no
requirement on directory layout.

## Example concept document (verbatim from the spec)

```markdown
---
type: BigQuery Table
title: Orders
description: One row per completed customer order.
resource: https://console.cloud.google.com/bigquery?p=acme&d=sales&t=orders
tags: [sales, revenue]
timestamp: 2026-05-28T14:30:00Z
---
# Schema
| Column | Type | Description |
|---------------|-----------|------------------------------------------|
| `order_id` | STRING | Globally unique order identifier. |
| `customer_id` | STRING | FK to [customers](/customers.md). |

# Joins
Joined with [customers](/customers.md) on `customer_id`.
```
