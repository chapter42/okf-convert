# okf-convert

[![CI](https://github.com/chapter42/okf-convert/actions/workflows/ci.yml/badge.svg)](https://github.com/chapter42/okf-convert/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Convert existing Markdown — local `.md` files or scraped web pages — into a
conformant [**Open Knowledge Format (OKF) v0.3**](https://github.com/open-knowledge-format/open-knowledge-format)
bundle: a folder of Markdown concept files with YAML frontmatter, per-document
image folders, bundle-relative cross-links, and a tag-grouped `index.md`.

The design splits cleanly into two halves:

- **Python does everything deterministic** — parsing, field derivation, image
  relocation, link rewriting, index generation, validation. No API key, no
  model, no network. Pure stdlib, zero dependencies.
- **An LLM fills only the semantic gaps** the script can't derive: a concept's
  `type`, a one-sentence `description`, and topical `tags`. Skip this step and
  the tool still emits a valid bundle with sane defaults.

It ships as a [Claude Code](https://docs.claude.com/en/docs/claude-code) skill
(LLM enrichment is handled by Claude itself), but the engine is a standalone
CLI you can run anywhere.

## Why

OKF is a vendor-neutral way to represent knowledge as plain Markdown + YAML so
that AI agents and humans can both read it. The upstream tooling includes a
*producer* that walks a BigQuery dataset and a skill that writes new bundles —
but nothing deterministic that turns the Markdown you already have (docs,
exports, web pages, an Obsidian vault) into a bundle. That's the gap this
fills.

## What it produces

A **flat** bundle — every concept is one `.md` file in a single folder:

```
docs/okf/
├── grounding.md          # a concept, with full frontmatter
├── grounding/            # that concept's images (same name, minus .md)
│   └── diagram.png
└── index.md              # auto-generated, grouped by tag; holds the bundle metadata
```

Each concept gets conformant frontmatter:

```yaml
---
type: Article
title: "How AI Search Grounding Actually Works"
description: A side-by-side analysis of how three AI platforms cite web sources.
resource: https://example.com/blog/grounding/
tags: [grounding, ai-search, citations]
sources:
  - { id: grounding, resource: https://example.com/blog/grounding/, title: "How AI Search Grounding Actually Works" }
generated: { by: okf-convert/0.3, at: "2026-06-13T14:51:03Z" }
---
```

And the bundle-root `index.md` carries the bundle metadata, followed by one
section per tag:

```markdown
---
okf_version: "0.3"
title: AI search notes
description: Articles on how AI search engines ground and cite. Use it for GEO questions.
---

# grounding

* [How AI Search Grounding Actually Works](/grounding.md) - A side-by-side analysis of how three AI platforms cite web sources.
```

> **Conformance note.** In OKF v0.3 the only required field is a non-empty
> `type`: it is what makes a `.md` file a concept. `title`, `description`, and
> `tags` are optional, but this tool still fills them for navigation —
> `title` deterministically, `description` from the LLM or the body's first
> sentence. The converter records the provenance it can know (`generated`, and
> a `sources` entry for a scraped URL) and never invents `verified`,
> `stale_after`, or `status`. See
> [`references/okf-spec-v0.3.md`](references/okf-spec-v0.3.md).

## Install

### As a Claude Code skill (recommended)

```bash
git clone https://github.com/chapter42/okf-convert.git
cp -R okf-convert ~/.claude/skills/okf-convert
cp okf-convert/commands/okf.md ~/.claude/commands/okf.md   # enables /okf
```

Restart Claude Code, then:

```
/okf https://example.com/some-article    # ingest one URL
/okf ./my-markdown-folder                 # convert a folder
```

Claude scrapes the page, runs the converter, fills in `type`, `description`,
and `tags`, and finalizes the bundle. To update the skill later, `git pull`
and copy the folder again.

### As a standalone CLI

No install needed beyond Python 3.10+:

```bash
python3 scripts/okf_convert.py --help
```

## Guide

A conversion is two commands with an optional step between them: `convert`
writes a draft bundle and a list of gaps, you (or an LLM) fill the gaps, and
`finalize` merges them, writes `index.md`, and validates.

### 1. Convert a folder of Markdown

```bash
python3 scripts/okf_convert.py convert --input ./my-docs --out ./docs/okf
```

Every `.md` file under `./my-docs` becomes one concept in `./docs/okf`,
whatever folder it was in. Files named `index.md` or `log.md` are skipped,
because OKF reserves those names. `--input` also takes a single file.

The command prints how many documents need enrichment and writes the details
to `./docs/okf/_okf_gaps.json`:

```json
[
  {
    "slug": "grounding",
    "source": "my-docs/Grounding.md",
    "title": "How AI Search Grounding Actually Works",
    "existing_tags": [],
    "missing": ["type", "description", "tags"],
    "body_excerpt": "How AI Search Grounding Actually Works. When a model answers…"
  }
]
```

Only documents with something missing are listed, and `missing` names exactly
the fields to fill.

### 2. Fill the gaps (optional)

Write a JSON file keyed by `slug`, with only the fields you are filling:

```json
{
  "grounding": {
    "type": "Article",
    "description": "A side-by-side analysis of how three AI platforms cite web sources.",
    "tags": ["grounding", "ai-search", "citations"]
  }
}
```

Hand `_okf_gaps.json` to any LLM for this, or write it by hand. Reuse a small
set of `type` values across the bundle, and pick tags that group related
concepts: in a flat bundle, tags are the navigation.

This is light work per document, so a small, cheap model is enough. For a
large folder, split the gaps into batches, write one JSON file per batch, and
pass them all to `finalize`. The Claude Code skill does exactly that: it
hands the batches to Haiku subagents and keeps the decisions that shape the
whole bundle (the list of types, the bundle description, the review) with the
session's own model.

### 3. Finalize

```bash
python3 scripts/okf_convert.py finalize --bundle ./docs/okf --enrichment enrich.json
```

Enrichment only fills **empty** fields; a value from the source document
always wins. New tags are added to the tags a document already had.

To skip the LLM entirely, leave out `--enrichment`. Every untyped document
then gets `--default-type` (default `Document`), and its `description` is the
first sentence of its body:

```bash
python3 scripts/okf_convert.py finalize --bundle ./docs/okf --default-type "Note"
```

### 4. Name the bundle

The first time you finalize a bundle, give it a title and a description. An
agent with access to many bundles reads the description to pick one, so say
what is in the bundle and when to use it:

```bash
python3 scripts/okf_convert.py finalize --bundle ./docs/okf \
  --title "AI search notes" \
  --description "Articles on how AI search engines ground and cite. Use it for GEO questions." \
  --license CC-BY-4.0
```

These land in the frontmatter of the root `index.md`, next to
`okf_version: "0.3"`. You only pass them once: every later `finalize` keeps
the frontmatter that is there, including keys you added by hand.

### 5. Ingest a web page

The converter does not fetch pages itself. Scrape the page to Markdown with
the tool of your choice, then:

```bash
python3 scripts/okf_convert.py convert \
  --url "https://example.com/blog/grounding/" --scraped /tmp/page.md --out ./docs/okf
python3 scripts/okf_convert.py finalize --bundle ./docs/okf --enrichment enrich.json
```

The concept is named after the last segment of the URL path (`grounding.md`),
`resource` is set to the URL, and the URL is recorded as a `sources` entry.
Images that sit next to the scraped file are moved into the bundle; remote
images stay as links.

### 6. Add to an existing bundle

Run `convert` and `finalize` again with the same `--out`. Existing concepts
are never overwritten: a new document whose name is taken gets a numeric
suffix (`grounding-2.md`). `finalize` rebuilds `index.md` from everything in
the bundle and leaves unchanged concept files byte-for-byte as they were.

### 7. Validate

```bash
python3 scripts/okf_convert.py validate --bundle ./docs/okf
```

| Finding | Examples | Exit code |
| :-- | :-- | :-- |
| **Error** — the bundle is not conformant | A frontmatter block that does not close or repeats a key. Frontmatter in a `log.md` or in an `index.md` below the bundle root. A `log.md` date heading that is not `YYYY-MM-DD`. | 1 |
| **Warning** — consumers ignore or misread it | A `.md` file without a `type` (not a concept). A timestamp without a UTC offset. A `status` other than `draft`, `stable`, `deprecated`. | 0, or 1 with `--strict` |

`validate` walks the whole tree, so it also works on nested bundles that this
tool did not write. Its frontmatter reader is shallow: it does not prove that
a block is valid YAML. For that, run the
[upstream validator](https://github.com/open-knowledge-format/open-knowledge-format/blob/main/skills/okf-generate/scripts/validate.py)
(needs PyYAML) on the bundle.

### 8. Add trust signals by hand

OKF lets a concept say who verified it, when it goes stale, and whether it is
still current. The converter never guesses these. Add them to a concept
yourself when you have a real basis:

```yaml
verified:
  - { by: "human:roy", at: "2026-12-02T10:00:00Z" }
stale_after: "2027-06-01"
status: deprecated
superseded_by: /new-grounding.md
```

They pass through every later `convert` and `finalize` verbatim. Note that a
verification only counts while its `at` is equal to or later than
`generated.at`.

### Upgrading a bundle made with an older version

Run `finalize` on it. That sets `okf_version: "0.3"` and rewrites `index.md`
in the v0.3 shape. Two things it does not do for concepts that are already in
the bundle:

- A leftover v0.1 `timestamp` is not turned into `generated`. Consumers may
  still fall back to it. (`convert` does migrate it for new source documents.)
- Frontmatter paths written without a leading `/` are not rewritten. Since
  v0.3 they resolve from the file's own directory, which in a flat bundle is
  the bundle root, so they keep working.

## Command reference

| Command | Options |
| :-- | :-- |
| `convert` | `--input <folder or file>` or `--url <url> --scraped <file>`; `--out <bundle>` (required); `--actor <actor>` sets `generated.by` (default `okf-convert/0.3`; use `human:<id>` for hand-written content) |
| `finalize` | `--bundle <bundle>` (required); `--enrichment <json> [<json> …]`; `--default-type <type>` (default `Document`); `--title`, `--description`, `--license` for the bundle metadata; `--keep-gaps` keeps `_okf_gaps.json` |
| `validate` | `--bundle <bundle>` (required); `--strict` exits 1 on warnings |

## What the engine handles deterministically

- Frontmatter parsing (built-in, structure-preserving — no PyYAML needed).
  Unknown keys and nested blocks (`verified`, `sources`, `executor`, …) pass
  through verbatim, and values that did not change are not re-serialized.
- `title` from frontmatter → H1 → filename; `generated: { by, at }` with `at`
  from a legacy `timestamp` → file mtime → now (RFC 3339, UTC); `resource`
  from frontmatter or the source URL.
- Values that YAML would misread (numbers, booleans, timestamps, `: `) are
  quoted.
- Tag extraction from frontmatter `tags` and inline `#hashtags`.
- Images relocated into a per-document folder (`foo.md` → `foo/`) with links
  rewritten; remote (`http(s)`) images left untouched.
- Inter-document links and `[[wikilinks]]` rewritten to bundle-relative
  `/slug.md`; broken links tolerated (as OKF requires).
- Incremental ingestion: repeated runs append without clobbering existing
  concepts (colliding slugs get a numeric suffix).
- `index.md` grouped by tag — the primary navigation axis for a flat bundle —
  with the bundle metadata (`okf_version`, `title`, `description`, `license`)
  in its frontmatter. Existing frontmatter there is kept.

## Limits

- The output is always flat. The folder structure of the source is not kept.
- A legacy `timestamp` without a UTC offset is not migrated: the converter
  cannot know the time zone. It stays in place and `convert` prints a warning.
- A body `# Citations` list (OKF v0.1) is left as it is. Turning prose
  citations into `sources` entries is a judgement, not a mechanical step.
- Cross-links are written as `/slug.md`. OKF consumers resolve that from the
  bundle root, but GitHub's Markdown preview resolves it from the repository
  root, so links only click through there when the bundle *is* the repository
  root.

## Examples

See [`examples/`](examples/). The canonical GA4 bundle from the upstream OKF
repository is the best ground-truth reference; fetch it with:

```bash
./examples/fetch-reference-bundle.sh
```

## Development

The converter is one stdlib-only script. The tests and the linter need a few
packages:

```bash
pip install -r requirements-dev.txt
pytest -v
ruff check .
```

Both run in CI on every push and pull request. See
[CONTRIBUTING.md](CONTRIBUTING.md) for how the tests are set up and what a
change needs. Release notes are in [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE) © 2026 Roy Huiskes.

OKF and the referenced sample bundles come from
[open-knowledge-format/open-knowledge-format](https://github.com/open-knowledge-format/open-knowledge-format)
(Apache-2.0, originally published by Google in
[GoogleCloudPlatform/knowledge-catalog](https://github.com/GoogleCloudPlatform/knowledge-catalog))
and are not redistributed here.
