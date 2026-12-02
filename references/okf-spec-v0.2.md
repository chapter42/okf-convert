# Open Knowledge Format (OKF) v0.2 — condensed reference

Source: the upstream spec at
https://github.com/GoogleCloudPlatform/knowledge-catalog/tree/main/okf
(`SPEC.md`, Version 0.2) and the Google Cloud blog "OKF v0.2 adds trust
signals". This is a working summary for the converter — consult the upstream
`SPEC.md` when a detail is ambiguous. Section numbers below (§) reference it.

## What OKF is

A vendor-neutral, human- and agent-friendly way to represent knowledge as a
**directory of Markdown files with YAML frontmatter**. No runtime, no SDK, no
schema registry. A bundle is shippable as a tarball, a git repo, or a plain
folder. v0.2 keeps that minimal core and adds one thing: first-class **trust
signals** for a corpus that is increasingly written and maintained by agents,
so a consumer can judge provenance, trust, freshness, lifecycle, and
attestation *before* reading the body.

## Bundle structure (§3)

- A **bundle** is a directory tree of `.md` files.
- Every non-reserved `.md` file is a **concept** (its **Concept ID** is the
  path minus `.md`).
- Concepts link to each other with ordinary Markdown links, forming a graph
  richer than the folder hierarchy alone.

### Reserved filenames

- `index.md` — optional, one per directory; supports progressive disclosure
  (§8). A grouped listing of the concepts beside it. **No frontmatter, with one
  exception:** a bundle-root `index.md` MAY carry an `okf_version` key (§12).
- `log.md` — optional; chronological change history, **newest first**, ISO 8601
  dates (§9).

Reserved files are NOT concepts and do NOT require a `type`.

## Frontmatter

### Required (§11) — exactly one field

- `type` — a short, non-empty string naming the kind of concept. Free-form, not
  registered centrally. Examples: `BigQuery Table`, `Dataset`, `Metric`,
  `Playbook`, `Reference`, `Article`, `Attested Computation`.

### Recommended (SHOULD, not required)

- `title` — human-readable display name.
- `description` — single-sentence summary.
- `resource` — URI/path identifying the underlying asset (for a scraped page,
  the source URL; for a DB table, the console link).
- `tags` — list of categorization strings.
- `generated` — see below (supersedes v0.1 `timestamp`).

Producers MAY add custom keys. Consumers MUST preserve unknown fields and MUST
NOT reject a concept for missing any optional family.

### Trust signals (all optional, all additive — §5)

**Provenance — `sources` (§5.1).** A list of materials a concept derives from.
Each entry: `resource` (REQUIRED within the entry — a URL, bundle-relative
path, or a *scope descriptor* like `all queries in project X`), optional `id`
(stable key for per-claim attribution), optional `title`, and optional
**credibility signals**: `author` (actor), `usage_count` (over a `usage_window`
sibling `{ from, to }`), `last_modified` (`YYYY-MM-DD`). OKF records the
signals, not a score — credibility is *inferred*. Per-claim attribution uses a
Markdown footnote whose label equals a `sources[].id`:

```markdown
The `events_` table is sharded daily.[^ga4-schema]

[^ga4-schema]: GA4 BigQuery Export schema
```

**Trust — `generated` and `verified` (§5.2).**

```yaml
generated: { by: reference_agent/gemini-2.5-pro, at: 2026-06-20T22:53:05Z }
verified:
  - { by: human:ahormati, at: 2026-06-25T09:00:00Z }
  - { by: process:finance-nightly, at: 2026-06-26T02:00:00Z }
```

- `generated.by` (REQUIRED within `generated`, an actor) + `generated.at` (ISO
  8601 datetime of the last meaningful content change).
- `verified` — a list of `{ by, at }` confirmation events. A single verifier MAY
  be a bare `{ by, at }` mapping; consumers MUST treat it as a one-element list.
- `verified` is independent of `generated.at` (content can change without
  re-confirmation, and vice versa).

**Trust tiers (§5.3)** derive from `verified`, lowest→highest:
`unverified` (no `verified`) → `machine-confirmed` (only non-`human:` actors) →
`human-reviewed` (any `human:<id>` actor).

**Lifecycle — `status` and `stale_after` (§5.4–5.5).**

```yaml
status: stable          # draft | stable | deprecated ; absent ⇒ stable
stale_after: 2026-12-31  # absolute date; stale when today >= stale_after
```

### Actor convention (§7)

Identity fields (`generated.by`, `verified[].by`, `sources[].author`) use:
`<producer>/<version>` for agents/tools (e.g. `reference_agent/gemini-2.5-pro`),
`human:<id>` for people, `process:<id>` for automated processes. Trust
classification keys off the `human:` prefix, so use it for hand-authored or
human-confirmed content.

## Attested Computation (§10)

A concept of `type: Attested Computation` carries a *sanctioned way to compute a
value*, so a consumer can confirm the agent ran the blessed computation instead
of improvising. It is its own concept; a `Metric`/table links to it. Contract
fields (in addition to the §5 families):

- `runtime` (REQUIRED for this type): `bigquery`, `postgres`, `dbt`, `python`,
  `Looker`, … — defines what `parameters` mean.
- `parameters`: list of `{ name, type, required }`.
- `computation`: optional path to the computation; absent ⇒ the body
  `# Computation` fence is the computation.
- `executor`: `{ resource, receipt }` — run instructions/code, and the fields a
  run must return (e.g. `[job_id, executed_sql, result]`).
- `attester`: `{ resource }` — deterministic (no-LLM) code that inspects a
  receipt and returns a verdict.

**Verification ≠ attestation (§10.6):** `verified` confirms the *definition*
matches policy (doc-level, stored); attestation confirms a single *run* produced
the value the sanctioned way (per-call, runtime, never stored in the bundle).

## Cross-linking (§6)

Two link forms: **bundle-relative absolute** (starts with `/`, recommended —
stable under moves) and **relative**. Links assert an untyped relationship.
Consumers MUST tolerate broken links. Path-valued fields (`resource`,
`sources[].resource`, `computation`, `executor.resource`, `attester.resource`)
accept an absolute URL, a `/`-rooted bundle path, or a relative path.

## Conformance (§11)

A bundle is conformant if:

1. Every non-reserved `.md` has a parseable YAML frontmatter block.
2. Every frontmatter block has a **non-empty `type`**.
3. Reserved files (`index.md`, `log.md`) follow §8/§9 when present.

Consumers MUST NOT reject a bundle for: missing optional fields, unknown `type`
values, unknown extra keys, broken cross-links, or missing `index.md`.

> **`type` is the only required field — confirmed by the reference
> implementation.** In v0.1 the reference validator was stricter than the prose
> (it demanded `type`+`title`+`description`+`timestamp`). In **v0.2 that is no
> longer true**: `reference_agent/bundle/document.py` declares
> `REQUIRED_FRONTMATTER_KEYS = ("type",)` and `validate()` raises only when
> `type` is empty. This converter validates against that `type`-only rule. It
> still *enriches* `title`/`description`/`tags` for navigation quality, but they
> are recommended, not required.

## Versioning (§12) & changes from v0.1 (§13)

This is version **0.2**. A bundle MAY declare `okf_version: "0.2"` in the
bundle-root `index.md` frontmatter (the only place frontmatter is allowed in an
`index.md`).

**Two breaking renames**, each with a v0.1 fallback:

- `timestamp` → `generated: { by, at }`. Consumers MAY fall back to a legacy
  `timestamp`. *This converter migrates a legacy `timestamp` into
  `generated.at`.*
- body `# Citations` list → `sources` frontmatter. Consumers SHOULD read
  `sources` and MAY still parse a legacy `# Citations` list. *This converter
  leaves an existing body `# Citations` block untouched (turning prose citations
  into structured `sources` is a semantic judgement, not a mechanical one).*

Everything else (bundle structure, reserved filenames, required `type`,
cross-linking, permissive conformance) carries forward unchanged. A plain v0.1
bundle drops into a v0.2 consumer unchanged.

## Example concept document (v0.2, verbatim from the spec, §5)

```markdown
---
type: Attested Computation
title: Revenue for fiscal year
description: Recognized revenue for a fiscal year, per Finance's definition.
tags: [finance, revenue]
status: stable
runtime: bigquery
parameters:
  - { name: year, type: integer, required: true }
executor:
  resource: references/skills/run-on-bq.md
  receipt: [job_id, executed_sql, result]
attester:
  resource: references/attesters/sql-equality.py
generated: { by: reference_agent/gemini-2.5-pro, at: 2026-06-28T14:00:00Z }
verified: { by: human:ahormati, at: 2026-06-25T09:00:00Z }
stale_after: 2026-12-31
sources:
  - id: rev-policy
    resource: https://wiki.acme/finance/revenue-recognition
    title: Revenue recognition policy
    author: team:finance-fpa
    last_modified: 2026-04-02
---

# Computation

    SELECT SUM(amount) AS revenue
    FROM finance.recognized_revenue
    WHERE fiscal_year = @year

Recognized revenue per the recognition policy.[^rev-policy]

[^rev-policy]: Revenue recognition policy
```
