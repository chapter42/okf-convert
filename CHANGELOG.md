# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.0] — 2026-12-02

Tracks **OKF v0.3**. The spec moved to
[open-knowledge-format/open-knowledge-format](https://github.com/open-knowledge-format/open-knowledge-format).

### Changed
- `generated.by` defaults to `okf-convert/0.3`, and the root `index.md`
  declares `okf_version: "0.3"`.
- `index.md` follows the v0.3 §8 shape: one `# tag` section per tag, entries
  as `* [Title](/slug.md) - description`. The type hint and the
  `# Knowledge Bundle` heading are gone.
- `finalize` keeps the frontmatter that the root `index.md` already has
  (§8.1), instead of overwriting the file.
- `validate` follows v0.3 §11 and walks the whole tree. Errors are
  conformance failures (unclosed frontmatter, a repeated key, frontmatter in
  `log.md` or a nested `index.md`, a bad `log.md` date heading). A `.md` file
  without a `type` is now a warning ("not a concept", §3.2), not a failure.
- A legacy `timestamp` is migrated only when it is a date or a date-time with
  a UTC offset (§5). One without an offset stays in place, with a warning.
- Values that did not change are no longer re-serialized (§4): a second
  `finalize` on an unchanged bundle rewrites nothing.

### Added
- `finalize --title`, `--description`, `--license` for the bundle metadata.
- `finalize --enrichment` takes several JSON files, so enrichment can be
  written in batches.
- `SKILL.md`: a *Model use* section. Per-document enrichment goes to Haiku
  subagents in batches; the type vocabulary, the bundle description, and the
  review stay with the session's model.
- `validate --strict` exits 1 on warnings.
- A test suite (`tests/`, pytest + PyYAML), a ruff configuration, and a CI
  workflow that runs both on Python 3.10 and 3.13.
- `CONTRIBUTING.md`, and a step-by-step guide in the README.
- Warnings for an unknown `status`, `superseded_by` without
  `status: deprecated`, and malformed `generated.at` / `stale_after`.
- `references/okf-spec-v0.3.md`, replacing the v0.2 reference.

### Fixed
- Scalars that YAML reads as a number, boolean, null, or timestamp are quoted
  (a title `2026` or a tag `yes` used to change type). So are values with
  ` #`, a trailing `:`, a backslash, or a newline.
- Timestamps in `generated` are written as quoted strings.
- A source document that repeats a frontmatter key no longer has the key
  emitted twice.
- An empty frontmatter block (`---` directly followed by `---`) is read as
  frontmatter.
- `examples/fetch-reference-bundle.sh` downloads from the new upstream
  repository.

## [0.2.0] — 2026-07-26

Tracks **OKF v0.2** (provenance and trust signals).

### Changed
- Conformance needs only a non-empty `type` (v0.2 §11), matching the
  reference implementation. The v0.1 four-field rule is gone.
- `generated: { by, at }` replaces `timestamp`; a legacy `timestamp` is
  migrated into `generated.at`.

### Added
- A scraped URL is recorded as a `sources` entry.
- `convert --actor` sets `generated.by`.
- Structure-preserving frontmatter: nested blocks (`verified`, `sources`,
  `executor`, `attester`, `parameters`) round-trip verbatim.
- The root `index.md` declares `okf_version`.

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
