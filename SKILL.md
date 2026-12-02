---
name: okf-convert
description: Convert Markdown documents and web pages into an Open Knowledge Format (OKF v0.3) bundle — a flat folder of Markdown concept files with YAML frontmatter (incl. provenance/trust signals), per-document image folders, cross-links, and a tag-grouped index.md. Use when the user wants to "convert to OKF", "make an OKF bundle", build a knowledge bundle from docs, or ingest a URL with `/okf <url>`. Deterministic Python does the mechanics; the LLM (you) only fills semantic gaps (type, description, tags).
---

# okf-convert

Turn existing Markdown — local `.md` files or scraped web pages — into a
conformant **Open Knowledge Format v0.3** bundle.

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

Read `references/okf-spec-v0.3.md` if you need the exact spec. **The only
required field is a non-empty `type`** (OKF v0.3 §4.1): it is what makes a
`.md` file a concept (§3.2). `title`/`description`/`tags` are still enriched
for navigation quality but are optional: `title` is derived deterministically,
`description` comes from the LLM (or the body's first sentence offline).
A legacy v0.1 `timestamp` is migrated into `generated: { by, at }`, provided
it is a date or a date-time with a UTC offset (§5). One without an offset is
left in place with a warning: ask the user for the time zone, don't guess.

## Model use: cheap model for the bulk, strong model for the decisions

Most of a conversion needs no model at all, and most of what is left is
simple. Spend accordingly:

| Work | Who does it |
| :-- | :-- |
| Parsing, links, images, index, validation | `scripts/okf_convert.py`. No model. |
| `type`, `description`, `tags` per document | The smallest model you can delegate to (in Claude Code: a subagent with `model: "haiku"`). |
| The type vocabulary, the bundle `title` and `description`, the review, anything about trust signals | You, the session's own model. |

**Up to 5 gaps:** enrich them yourself. Starting a subagent costs more than
it saves.

**More than 5 gaps:**

1. **Decide the type vocabulary first.** Skim the `title` values in
   `_okf_gaps.json` and the types already in the bundle
   (`grep -h '^type:' <bundle>/*.md | sort | uniq -c`). Fix a short list, 3–8
   types. This is the decision that keeps a bundle consistent, so it is yours.
2. **Fan out.** Split the gap entries into batches of about 20 and start one
   small-model subagent per batch, all in one message so they run in
   parallel. Give each one this brief, filled in:

   > Read `<bundle>/_okf_gaps.json`. Handle only these slugs: `<slugs>`.
   > For each entry, fill only the fields listed in its `missing`, based on
   > its `title` and `body_excerpt` and nothing else:
   > - `type`: exactly one of `<type list>`.
   > - `description`: one factual sentence, no marketing tone.
   > - `tags`: 2–6 lowercase topical tags. Prefer these existing tags when
   >   they fit: `<tags already in the bundle>`. Do not repeat
   >   `existing_tags`.
   >
   > Write `{ "<slug>": { ... } }` as JSON to `/tmp/okf_enrich_<n>.json`.
   > Reply with the file path and one line for every entry you were unsure
   > about. Do not edit any other file.
3. **Review, then finalize.** Read the batch files. Fix a `type` that is not
   on your list, tags that are near-duplicates of each other (`seo` and
   `search-engine-optimization`), and the entries a subagent flagged. Read the
   source document yourself only for those. Then pass all files at once:
   `finalize --bundle <bundle> --enrichment /tmp/okf_enrich_*.json`.

Never delegate these: `verified`, `stale_after`, `status`, the time zone of
a `timestamp` without an offset, and the bundle `description`. They need the
user or the whole picture, not an excerpt.

If you cannot start subagents on a smaller model, do the enrichment yourself
in batches. The result is the same; it only costs more.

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
   first-class provenance (OKF v0.3 §5.1).
4. **Enrich the gap.** Read `./docs/okf/_okf_gaps.json` (one entry). Decide a
   concise `type`, a one-sentence `description`, and a few `tags` from the body
   excerpt. See *Enrichment guidance* below.
5. **Finalize** with your enrichment:
   ```bash
   python3 scripts/okf_convert.py finalize \
     --bundle ./docs/okf --enrichment /tmp/okf_enrich.json
   ```
   When the bundle is new, also pass the bundle metadata (see *Bundle
   metadata* below).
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
   For more than a handful of gaps, follow *Model use* above: batches on a
   small model, one `finalize` at the end with all batch files.
3. **Finalize**:
   ```bash
   python3 scripts/okf_convert.py finalize --bundle ./docs/okf \
     --enrichment /tmp/okf_enrich.json
   ```
   This merges enrichment (filling only EMPTY fields — never overwriting source
   values), regenerates `index.md` grouped by tag, validates, and removes
   `_okf_gaps.json`.

## Bundle metadata

The bundle-root `index.md` carries the bundle metadata (OKF v0.3 §8.1).
`finalize` always writes `okf_version: "0.3"`. The rest is yours to supply the
first time you finalize a bundle:

```bash
python3 scripts/okf_convert.py finalize --bundle ./docs/okf \
  --enrichment /tmp/okf_enrich.json \
  --title "Acme retail analytics" \
  --description "Tables and metrics for Acme retail. Use it for sales questions." \
  --license CC-BY-4.0
```

- `--title` — a display name for the bundle.
- `--description` — one sentence on the bundle's scope *and when to use it*.
  An agent with many bundles reads this to pick one.
- `--license` — an SPDX expression. Pass it only when the user states one.

Frontmatter that is already in the root `index.md` is kept on every later
`finalize`; a flag only replaces the key it names.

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

### Trust signals (optional, hand-authored)

The converter fills `type`/`description`/`tags` and records `generated` +
`sources`. The remaining families are **not** things to guess during
enrichment — add them only when you have a real basis, editing the concept
directly (the converter round-trips them verbatim on the next `finalize`):

- `verified: [{ by, at }]` — add only for a genuine confirmation. Use
  `human:<id>` for a human sign-off (→ trust tier `human-reviewed`),
  `process:<id>` for an automated check. **Never fabricate a verification** —
  that defeats the entire point of the trust tiers. A verification counts only
  while its `at` is equal to or later than `generated.at` (§5.3).
- `status` (`draft`|`stable`|`deprecated`) and `stale_after` (a date, or a
  date-time with an offset) — lifecycle facts, set them if you actually know
  them. For a retired concept with a replacement, add
  `superseded_by: /<slug>.md` next to `status: deprecated` (§5.4).
- Your own keys are fine at any level. Name them `x-<producer>-<name>` (§4.1).
- `sources` credibility signals (`author`, `usage_count` + `usage_window`,
  `last_modified`) — objective per-source facts, not opinions.
- `type: Attested Computation` with `runtime`/`parameters`/`executor`/`attester`
  — for a value that must be computed a sanctioned way (see the spec ref §10).

## Validate

```bash
python3 scripts/okf_convert.py validate --bundle ./docs/okf
```
Checks the whole tree against OKF v0.3 §11. **Errors** (exit 1) are
conformance failures: a frontmatter block that does not close or repeats a
key, frontmatter in a `log.md` or in an `index.md` below the bundle root, a
`log.md` date heading that is not `YYYY-MM-DD`. **Warnings** are shapes that
consumers ignore or read differently: a `.md` file without a `type` (not a
concept, §3.2), a timestamp that is not RFC 3339, an unknown `status`. Add
`--strict` to exit 1 on warnings too.

The built-in reader is shallow and does not prove that a block is valid YAML.
For a full check, run the upstream validator (needs PyYAML):
`skills/okf-generate/scripts/validate.py` in
[open-knowledge-format/open-knowledge-format](https://github.com/open-knowledge-format/open-knowledge-format).

## Reference example

`examples/fetch-reference-bundle.sh` downloads the canonical GA4 bundle from
the upstream OKF repository into `examples/ga4-official/`. It is a **v0.3**
bundle and a useful ground-truth for real OKF frontmatter and structure. See
`examples/README.md` for what to notice.

## Notes

- Pure Python stdlib — no `pip install`. A minimal, structure-preserving
  frontmatter parser is built in, so PyYAML is not required; nested keys
  the parser doesn't model (`verified`, `sources`, `executor`, …) round-trip
  verbatim rather than being reserialized.
- The generated bundle-root `index.md` declares `okf_version: "0.3"` (the one
  place OKF permits `index.md` frontmatter).
- Values the converter does not change are not re-serialized (§4), so a second
  `finalize` on an unchanged bundle rewrites nothing.
- Reserved files (`index.md`, `log.md`) are never treated as concepts.
- Cross-links are written as `/slug.md`, which resolves from the bundle root.
  `[[wikilinks]]` are not links in OKF, so they are converted.
- Broken cross-links are tolerated by OKF consumers and left verbatim.
