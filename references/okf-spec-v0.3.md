# Open Knowledge Format (OKF) v0.3 — condensed reference

Source: the upstream spec at
https://github.com/open-knowledge-format/open-knowledge-format (`SPEC.md`,
Version 0.3). OKF moved there from `GoogleCloudPlatform/knowledge-catalog`
(v0.1, v0.2), which is now a frozen snapshot. This is a working summary for the
converter — consult the upstream `SPEC.md` when a detail is ambiguous. Section
numbers below (§) reference it.

## What OKF is

A vendor-neutral way to represent knowledge as a **directory of Markdown files
with YAML frontmatter**. No runtime, no SDK, no schema registry. v0.3 makes the
v0.2 text precise (which files are concepts, how paths resolve, what a
timestamp looks like) and adds three optional things: `superseded_by`, bundle
metadata in the root `index.md`, and rules for extension keys.

## Bundle structure (§3)

- A **bundle** is a directory tree. The **bundle root** is its top directory.
- A `.md` file is a **concept** only when it is not reserved and its
  frontmatter has a non-empty `type` (§3.2). Its **Concept ID** is the path
  minus `.md`.
- A `.md` file with no frontmatter or no `type` is **not a concept**. Consumers
  skip it, validators warn, conformance is unaffected. This is what lets a
  bundle hold a `README.md` or `SKILL.md`.
- A file that does not end in `.md` is an **asset** (an image, attester code).
- Files and directories that start with `.` are not part of the bundle.

### Reserved filenames (§3.1)

- `index.md` — optional, any directory; a listing for progressive disclosure
  (§8). **No frontmatter below the bundle root.** The bundle-root `index.md`
  MAY carry the bundle metadata (§8.1).
- `log.md` — optional; change history, newest date first, `## YYYY-MM-DD`
  headings, **no frontmatter** (§9).

## Frontmatter (§4)

Syntax rules: the file starts with a line that is exactly `---`, and the block
ends at the next such line. It parses as a YAML 1.2 mapping. No duplicate keys.
Quote values that look like numbers or booleans (`okf_version: "0.3"`). A
producer that modifies a file does not re-serialize values it did not change
and keeps the keys it does not know.

### Required — exactly one field

- `type` — a short, non-empty string naming the kind of concept. Free-form.

### Optional

- `title`, `description` (one sentence), `resource` (URI of the underlying
  asset), `tags` (a YAML **list**; a scalar `tags` value is one tag, never
  split at commas by a consumer).
- **Extension keys** are allowed at every level. Name your own
  `x-<producer>-<name>`; future OKF versions will not define `x-` keys.

### Timestamps (§5)

The timestamp keys are `generated.at`, `verified[].at`, `stale_after`,
`sources[].last_modified`, `usage_window.from`, and `usage_window.to`. Two
forms are valid, nothing else:

| Form | Example | Meaning |
| :-- | :-- | :-- |
| Date-time with offset | `"2026-06-30T14:00:00Z"` | That instant. |
| Date only | `"2026-06-30"` | Start of that day in UTC. |

A date-time **without an offset is invalid**. Use the date-time form for
`generated.at` and `verified[].at`, because consumers compare the two.

### Provenance — `sources` (§5.1)

A list of materials a concept derives from. Each entry: `resource` (REQUIRED in
the entry — a URL, a path in the bundle, or a scope descriptor), optional `id`,
`title`, and the credibility signals `author` (an actor), `usage_count` (over a
`usage_window` `{ from, to }`), `last_modified`. OKF records signals, not a
score. Per-claim attribution is a Markdown footnote whose label is a
`sources[].id`.

### Trust — `generated` and `verified` (§5.2, §5.3)

```yaml
generated: { by: reference_agent/gemini-2.5-pro, at: "2026-06-20T22:53:05Z" }
verified:
  - { by: "human:ahormati", at: "2026-06-25T09:00:00Z" }
```

- `generated.by` is REQUIRED in `generated`. `generated.at` is the time of the
  last *meaningful* content change (not a format or link fix).
- A `verified` event needs both `by` and `at`. A bare `{ by, at }` mapping is a
  list with one item.
- **A verification is current only when its `at` is equal to or later than
  `generated.at`.** Trust tiers come from current events only: none ⇒
  `unverified`; only non-`human:` actors ⇒ `machine-confirmed`; a `human:<id>`
  actor ⇒ `human-reviewed`. (Breaking change from v0.2: an agent rewrite after
  a human review drops the concept back down.)

### Lifecycle (§5.4, §5.5)

- `status`: `draft` | `stable` | `deprecated`. Absent ⇒ `stable`. Any other
  value is *not* stable.
- `superseded_by`: one path to the replacement concept. Only meaningful with
  `status: deprecated`. To move or rename a concept, leave a deprecated stub at
  the old path with `superseded_by`.
- `stale_after`: an absolute instant. Stale means "check again", not "false".
  Do not invent one. A value that does not parse is never fresh.

### Actors (§7)

`<producer>/<version>` for agents and tools, `<scheme>:<id>` for the rest:
`human:`, `team:`, `process:`. Only `human:` gives the human-reviewed tier.

## Links and paths (§6)

One rule for body links **and** path fields (`resource`, `sources[].resource`,
`computation`, `executor.resource`, `attester.resource`, `superseded_by`):

1. A value with a URI scheme is an absolute URL.
2. A value that starts with `/` resolves from the **bundle root**.
3. Any other value resolves from the **directory of the file that contains it**.

Both in-bundle forms are valid and v0.3 recommends neither. Rule 3 is the other
breaking change from v0.2, where bare path fields were written from the bundle
root. Only `[text](target)` links are links; `[[wikilinks]]` are not. Broken
links are accepted. Spaces and reserved characters are percent-encoded.

## Index files and bundle metadata (§8)

An index body is sections of entries:

```markdown
# Section heading

* [Title](relative-url) - short description
```

The bundle-root `index.md` MAY have frontmatter with these optional keys:

```yaml
---
okf_version: "0.3"
title: Acme retail analytics
description: Tables and metrics for Acme retail. Use it for sales questions.
license: CC-BY-4.0
---
```

A producer that regenerates `index.md` **MUST keep the existing frontmatter**
of the bundle-root `index.md`.

## Attested Computation (§10)

A concept of `type: Attested Computation` carries a sanctioned way to compute a
value. Fields: `runtime` (REQUIRED for this type), `parameters` (entries need
`name` and `type`; `required` defaults to `false`), `computation` (a path, or
else the first fenced block under a `Computation` heading), `executor`
(`{ resource, receipt }`), `attester` (`{ resource }`). No `runtime` or no
`attester` ⇒ never shown as attested. `verified` confirms the definition;
attestation confirms one run and is never stored in the bundle.

## Conformance (§11)

A bundle is conformant when:

1. Each frontmatter block in a `.md` file parses as a YAML mapping.
2. Each reserved file (`index.md`, `log.md`) agrees with §8 and §9.

That is all. `type` decides whether a file is a concept, not whether the bundle
conforms. Consumers MUST NOT reject a bundle for missing optional fields,
unknown types, unknown keys, broken links, or a missing `index.md`.

## What this converter does with it

- Gives every converted document a `type`, so each one is a concept.
- Writes `generated: { by, at }` with a quoted date-time. Migrates a legacy
  v0.1 `timestamp` when it has an offset or is a date; leaves one without an
  offset in place and warns, because it cannot know the time zone.
- Records a scraped URL as a `sources` entry.
- Writes the bundle metadata to the root `index.md` and keeps any frontmatter
  that is already there.
- Writes cross-links as `/slug.md` (rule 2) and image links as `slug/image`
  (rule 3). Both are valid in a flat bundle.
- Never invents `verified`, `stale_after`, `status`, or an attested
  computation. When a source document has them, they pass through verbatim.
- Leaves a body `# Citations` list (v0.1) untouched: turning prose citations
  into `sources` entries is a judgement, not a mechanical step.
