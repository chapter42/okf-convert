---
name: okf-convert
description: Convert Markdown documents and web pages into an Open Knowledge Format (OKF v0.2) bundle — a flat folder of Markdown concept files with YAML frontmatter (incl. v0.2 provenance/trust signals), per-document image folders, cross-links, and a tag-grouped index.md. Use when the user wants to "convert to OKF", "make an OKF bundle", build a knowledge bundle from docs, or ingest a URL with `/okf <url>`. Deterministic Python does the mechanics; the LLM (you) only fills semantic gaps (type, description, tags).
---

# okf-convert

Turn existing Markdown — local `.md` files or scraped web pages — into a
conformant **Open Knowledge Format v0.2** bundle.

Design contract:
- **Output is flat.** Every concept is one `.md` file in a single folder.
- **Images** for a doc `foo.md` go into a sibling folder `foo/` (same name,
  minus extension), and links are rewritten to `foo/<image>`.
- **Python does everything deterministic** (`scripts/okf_convert.py`).
- **You (the LLM) only fill the gaps** the script can't derive: `type`,
  `description`, and semantic `tags`. Never redo what the script already did.
- **Trust signals are preserved, never fabricated.** The converter emits the
  provenance it can *know* (`generated`, and a `sources` entry for a scraped
  URL). It never invents `verified`, an `Attested Computation`, or
  `stale_after` — those are authored by a human or a verifying process. Any
  such block already present in a source doc round-trips verbatim through
  convert → finalize.

Read `references/okf-spec-v0.2.md` if you need the exact spec. **Conformance
(OKF v0.2 §11): the only required field is a non-empty `type`.** This matches
Google's reference validator (`reference_agent/bundle/document.py` →
`REQUIRED_FRONTMATTER_KEYS = ("type",)`) — v0.1's stricter 4-field rule is
gone. `title`/`description`/`tags` are still enriched for navigation quality
but are recommended, not required: `title` is derived deterministically,
`description` comes from the LLM (or the body's first sentence offline).
`timestamp` is superseded by `generated: { by, at }` (§13.1) — the converter
migrates any legacy `timestamp` into `generated.at`.

## Trigger: `/okf <url>` — ingest a single URL

The fast path. Ingest one web page as one OKF concept.

1. **Scrape** the URL to Markdown. Prefer Firecrawl (`firecrawl_scrape` with
   `formats: ["markdown"]`); fall back to the `markitdown` skill. Save it to a
   temp file, e.g. `/tmp/okf_scrape.md`. Put the page's H1 or `<title>` as a
   leading `# Heading` if the markdown lacks one.
2. **Download referenced images** (if any) next to the temp file so the script
   can relocate them; leave remote-only images as `https://…` links.
3. **Convert** into the target bundle (default `./docs/okf`, or wherever the
   user points):
   ```bash
   python3 scripts/okf_convert.py convert \
     --url "<the url>" --scraped /tmp/okf_scrape.md --out ./docs/okf
   ```
   `resource:` is set to the URL, `generated: { by, at }` records this
   conversion (override the actor with `--actor human:<id>` or
   `--actor <producer>/<version>`), and a `sources` entry records the URL as
   first-class provenance (OKF v0.2 §5.1).
4. **Enrich the gap.** Read `./docs/okf/_okf_gaps.json` (one entry). Decide a
   concise `type`, a one-sentence `description`, and a few `tags` from the body
   excerpt. See *Enrichment guidance* below.
5. **Finalize** with your enrichment:
   ```bash
   python3 scripts/okf_convert.py finalize \
     --bundle ./docs/okf --enrichment /tmp/okf_enrich.json
   ```
6. Report the new concept's path and tags. Repeated `/okf` calls append to the
   same bundle without clobbering existing concepts.

## Workflow: convert a folder of Markdown

1. **Convert** the whole tree into a flat draft bundle:
   ```bash
   python3 scripts/okf_convert.py convert --input <src-folder> --out ./docs/okf
   ```
   This parses frontmatter, derives `title`/`timestamp`/`resource`, extracts
   existing tags (frontmatter + `#hashtags`), relocates images into per-doc
   folders, rewrites inter-doc + `[[wikilinks]]` to bundle-relative `/slug.md`,
   and writes `_okf_gaps.json`.
2. **Enrich the gaps.** Read `_okf_gaps.json`. For each entry, fill only the
   listed `missing` fields. Write the result to `/tmp/okf_enrich.json` keyed by
   `slug` — include only fields you're filling:
   ```json
   {
     "customers": {"type": "Reference Doc", "description": "…", "tags": ["crm"]},
     "orders": {"description": "…"}
   }
   ```
   For large folders, enrich in batches; you can run `finalize` once at the end.
3. **Finalize**:
   ```bash
   python3 scripts/okf_convert.py finalize --bundle ./docs/okf \
     --enrichment /tmp/okf_enrich.json
   ```
   This merges enrichment (filling only EMPTY fields — never overwriting source
   values), regenerates `index.md` grouped by tag, validates, and removes
   `_okf_gaps.json`.

## Offline mode (no LLM)

Skip enrichment entirely and give every untyped doc a default type:
```bash
python3 scripts/okf_convert.py finalize --bundle ./docs/okf --default-type "Document"
```
The bundle is still valid OKF — just with blander metadata.

## Enrichment guidance (the only LLM judgement)

- **`type`** — a short noun phrase for the *kind* of thing: `Article`,
  `Reference Doc`, `Runbook`, `Playbook`, `API Endpoint`, `Tutorial`,
  `Concept`, `Dataset`. Reuse types across the bundle for consistency; don't
  invent a unique type per document.
- **`description`** — one factual sentence. No marketing tone.
- **`tags`** — 2–6 lowercase topical tags. These are the bundle's navigation
  axis (the flat layout has no folders), so prefer tags that group related
  concepts. Don't duplicate `existing_tags` — they're already kept.
- Base every field on the actual `body_excerpt`. Don't hallucinate.

### v0.2 trust signals (optional, hand-authored)

The converter fills `type`/`description`/`tags` and records `generated` +
`sources`. The remaining v0.2 families are **not** things to guess during
enrichment — add them only when you have a real basis, editing the concept
directly (the converter round-trips them verbatim on the next `finalize`):

- `verified: [{ by, at }]` — add only for a genuine confirmation. Use
  `human:<id>` for a human sign-off (→ trust tier `human-reviewed`),
  `process:<id>` for an automated check. **Never fabricate a verification** —
  that defeats the entire point of v0.2's trust tiers.
- `status` (`draft`|`stable`|`deprecated`) and `stale_after` (`YYYY-MM-DD`) —
  lifecycle facts, set them if you actually know them.
- `sources` credibility signals (`author`, `usage_count` + `usage_window`,
  `last_modified`) — objective per-source facts, not opinions.
- `type: Attested Computation` with `runtime`/`parameters`/`executor`/`attester`
  — for a value that must be computed a sanctioned way (see the spec ref §10).

## Validate

```bash
python3 scripts/okf_convert.py validate --bundle ./docs/okf
```
Exits non-zero and lists any concept missing the one required field, `type`
(OKF v0.2 §11). Optional families are never required for conformance.

## Reference example

`examples/ga4-official/` is Google's own canonical GA4 bundle (verbatim, minus
its generated `viz.html`). It is a **v0.1-form** bundle (uses `timestamp`, a
body `# Citations` list) — fully consumable under v0.2's backward-compatibility,
and a useful ground-truth for real OKF frontmatter and structure. See
`examples/README.md` for what to notice.

## Notes

- Pure Python stdlib — no `pip install`. A minimal, structure-preserving
  frontmatter parser is built in, so PyYAML is not required; nested v0.2 keys
  the parser doesn't model (`verified`, `sources`, `executor`, …) round-trip
  verbatim rather than being reserialized.
- The generated bundle-root `index.md` declares `okf_version: "0.2"` (the one
  place OKF permits `index.md` frontmatter).
- Reserved files (`index.md`, `log.md`) are never treated as concepts.
- Broken cross-links are tolerated by OKF consumers and left verbatim.
