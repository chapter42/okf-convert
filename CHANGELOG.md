# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] — 2026-06-13

Initial release.

### Added
- `scripts/okf_convert.py` — deterministic engine (Python stdlib only, no
  dependencies) with three sub-commands:
  - `convert` — a folder of Markdown or a single scraped page → a flat draft
    OKF bundle plus `_okf_gaps.json`.
  - `finalize` — merge LLM enrichment, generate a tag-grouped `index.md`,
    validate.
  - `validate` — conformance check.
- Deterministic mechanics: frontmatter parsing (built-in minimal YAML parser),
  `title`/`timestamp`/`resource` derivation, tag extraction from frontmatter
  and inline `#hashtags`, per-document image relocation (`foo.md` → `foo/`),
  and rewriting of inter-document links and `[[wikilinks]]` to bundle-relative
  `/slug.md`.
- Conformance validated against the **reference implementation's** stricter
  4-field rule (`type`, `title`, `description`, `timestamp`), not just the
  prose spec's single required `type`. Verified against Google's own canonical
  GA4 bundle.
- Offline mode: `finalize --default-type` fills missing types and derives a
  `description` from the body's first sentence, so a valid bundle is produced
  with no LLM at all.
- Incremental ingestion: repeated runs append to an existing bundle without
  clobbering concepts (slug collisions get a numeric suffix).
- URL-aware slugs: a scraped URL is slugged from its path segment, not the
  temp filename.
- `SKILL.md` — Claude Code skill definition and workflow.
- `commands/okf.md` — `/okf <url-or-folder>` slash-command alias.
- `references/okf-spec-v0.1.md` — condensed OKF v0.1 reference, including the
  prose-spec-vs-reference-implementation discrepancy.
- `examples/fetch-reference-bundle.sh` — download Google's GA4 reference bundle
  on demand (kept out of this repo for licensing reasons).
