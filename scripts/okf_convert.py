#!/usr/bin/env python3
"""okf_convert.py — deterministic engine for converting Markdown into an
Open Knowledge Format (OKF) v0.2 bundle.

This script does everything that can be done WITHOUT semantic judgement:
parse frontmatter, derive title, record provenance (`generated`, and a
`sources` entry for a scraped URL), extract existing tags, relocate images
into per-document folders, rewrite inter-document links to bundle-relative
paths, generate index.md, and validate conformance.

The one thing it deliberately does NOT do is invent a `type`, write a
`description`, or guess semantic `tags` when the source has none. Those gaps
are emitted to `_okf_gaps.json` for an LLM (Claude, via the skill) to fill,
and merged back in during `finalize`. Run `finalize --default-type` to skip
the LLM step entirely and stay fully offline.

It also never fabricates trust signals it cannot know: `verified`, an
`Attested Computation`, or `stale_after` are authored by a human or a
verifying process, not guessed by a converter. When present in a source doc
they are preserved verbatim through convert/finalize (see `Frontmatter`).

OKF v0.2 notes (see references/okf-spec-v0.2.md):
  - Conformance (§11) requires only a non-empty `type`. The reference
    implementation agrees: reference_agent/bundle/document.py declares
    `REQUIRED_FRONTMATTER_KEYS = ("type",)`.
  - `timestamp` is superseded by `generated: { by, at }` (§5.2, §13.1); this
    script migrates a legacy `timestamp` into `generated.at`.
  - `sources` (frontmatter) supersedes a body `# Citations` list (§13.1).

Sub-commands:
    convert   folder/file of .md  -> flat draft bundle + _okf_gaps.json
    finalize  draft bundle + enrichment json -> final frontmatter + index.md + validate
    validate  conformance check only

Stdlib only. A minimal, structure-preserving frontmatter parser is built in,
so no PyYAML needed; nested keys the parser does not model are round-tripped
verbatim rather than reserialized.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import shutil
import sys
from pathlib import Path

# Reserved filenames are not concept documents and never need a `type`.
RESERVED = {"index.md", "log.md"}
# Emission order: recommended v0.2 keys first, then any custom keys (preserved).
RECOMMENDED_ORDER = [
    "type", "title", "description", "resource", "tags",
    "status", "stale_after", "sources", "generated", "verified",
]
# OKF v0.2 §11: `type` is the only always-required frontmatter key. This matches
# the reference implementation (reference_agent/bundle/document.py ::
# REQUIRED_FRONTMATTER_KEYS = ("type",)). `title`/`description`/`generated` are
# recommended (SHOULD), not required — we still enrich them for navigation, but
# a bundle is conformant with `type` alone.
REQUIRED = ["type"]
# The actor recorded in `generated.by` when converting (OKF v0.2 §7 convention:
# `<producer>/<version>`). Override with `convert --actor`.
DEFAULT_ACTOR = "okf-convert/0.2"
OKF_VERSION = "0.2"


# --------------------------------------------------------------------------- #
# Frontmatter: a structure-preserving model (minimal YAML, no dependency)
# --------------------------------------------------------------------------- #
# The tool patches only the keys it manages and re-emits every other key
# verbatim. That keeps hand-authored nested v0.2 trust blocks (`verified`,
# `sources`, an Attested Computation's `executor`/`attester`/`parameters`)
# losslessly intact across convert -> finalize, without reimplementing YAML.

_FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
_COMPLEX = object()  # sentinel: value is nested; preserve its raw text verbatim
# A flow scalar must be quoted if it could confuse a YAML reader inside `{...}`.
_FLOW_QUOTE_RE = re.compile(r"[,\{\}\[\]]|:\s|^\s|\s$")


def _coerce(value: str):
    """Strip matching quotes from a scalar; leave everything else as text."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1]
    return value


def _emit_scalar(v) -> str:
    """Emit a top-level plain scalar, quoting only when YAML would misread it."""
    s = str(v)
    if s == "" or s[0] in "[{>|*&!%@`\"'" or ": " in s or s.strip() != s:
        return '"' + s.replace('"', '\\"') + '"'
    return s


def _emit_flow(v) -> str:
    """Emit a scalar inside a flow mapping/sequence (`{ ... }` / `[ ... ]`),
    where `,`, braces, brackets and `: ` also terminate a plain scalar."""
    s = str(v)
    if s == "" or _FLOW_QUOTE_RE.search(s) or s[0] in "\"'#&*!|>%@`":
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return s


def _render_entry(key: str, value) -> str:
    """Render a managed key/value the tool set itself. Handles the small set of
    shapes the tool produces: scalars, flat scalar lists (`tags`), an inline
    mapping (`generated`), and a block list of inline mappings (`sources`)."""
    if isinstance(value, dict):
        inner = ", ".join(f"{k}: {_emit_flow(x)}" for k, x in value.items())
        return f"{key}: {{ {inner} }}"
    if isinstance(value, list):
        if value and all(isinstance(x, dict) for x in value):
            lines = [f"{key}:"]
            for item in value:
                inner = ", ".join(f"{k}: {_emit_flow(x)}" for k, x in item.items())
                lines.append(f"  - {{ {inner} }}")
            return "\n".join(lines)
        rendered = ", ".join(_emit_scalar(x) for x in value)
        return f"{key}: [{rendered}]"
    return f"{key}: {_emit_scalar(value)}"


def _is_top_key(line: str) -> bool:
    """True when `line` begins a new top-level frontmatter key (not indented,
    not a block-sequence item, not a comment, and containing a `key:`)."""
    if not line or line[0] in (" ", "\t"):
        return False
    stripped = line.strip()
    if stripped.startswith(("#", "- ")) or stripped == "-":
        return False
    return bool(re.match(r"^[^:\s][^:]*:", line))


def _shallow_value(key_line: str, cont_lines: list[str]):
    """Best-effort structured read of one entry. Returns a scalar or a flat
    list of scalars when confident; `_COMPLEX` for anything nested (which the
    caller then preserves verbatim); `""` for an empty value."""
    inline = key_line.split(":", 1)[1].strip()
    if inline:
        if inline.startswith("[") and inline.endswith("]"):
            inner = inline[1:-1]
            if "{" in inner:
                return _COMPLEX
            return [_coerce(x) for x in inner.split(",") if x.strip()]
        if inline[0] in "{":
            return _COMPLEX
        return _coerce(inline)
    # Empty inline value: inspect continuation lines for a flat scalar block list.
    nonblank = [l for l in cont_lines if l.strip() and not l.lstrip().startswith("#")]
    if not nonblank:
        return ""
    for l in nonblank:
        s = l.lstrip()
        if not s.startswith("- "):
            return _COMPLEX  # indented mapping / nested block -> preserve verbatim
        item = s[2:].strip()
        if not item or item[0] in "{[" or ": " in item:
            return _COMPLEX
    return [_coerce(l.lstrip()[2:]) for l in nonblank]


class Frontmatter:
    """Ordered, structure-preserving frontmatter. Reads are shallow; unmanaged
    keys keep their exact source text and are re-emitted unchanged."""

    def __init__(self, entries: list[dict], preamble: list[str] | None = None):
        self.entries = entries
        self.preamble = preamble or []

    @classmethod
    def parse(cls, block: str) -> "Frontmatter":
        lines = block.split("\n")
        i, n = 0, len(lines)
        preamble: list[str] = []
        while i < n and not _is_top_key(lines[i]):
            preamble.append(lines[i])
            i += 1
        entries: list[dict] = []
        while i < n:
            key_line = lines[i]
            raw = [key_line]
            i += 1
            while i < n and not _is_top_key(lines[i]):
                raw.append(lines[i])
                i += 1
            key = key_line.split(":", 1)[0].strip()
            entries.append({
                "key": key,
                "raw": "\n".join(raw),
                "value": _shallow_value(key_line, raw[1:]),
                "managed": False,
            })
        return cls(entries, preamble)

    def _entry(self, key: str) -> dict | None:
        for e in self.entries:
            if e["key"] == key:
                return e
        return None

    def has(self, key: str) -> bool:
        return self._entry(key) is not None

    def get(self, key: str, default=None):
        e = self._entry(key)
        if e is None or e["value"] is _COMPLEX:
            return default
        return e["value"]

    def set(self, key: str, value) -> None:
        e = self._entry(key)
        if e is not None:
            e["value"], e["managed"], e["raw"] = value, True, None
        else:
            self.entries.append({"key": key, "value": value, "managed": True, "raw": None})

    def pop(self, key: str) -> None:
        self.entries = [e for e in self.entries if e["key"] != key]

    def _ordered_keys(self) -> list[str]:
        present = [e["key"] for e in self.entries]
        first = [k for k in RECOMMENDED_ORDER if k in present]
        rest = [k for k in present if k not in RECOMMENDED_ORDER]
        return first + rest

    def render(self) -> str:
        out = ["---"]
        out.extend(self.preamble)
        for key in self._ordered_keys():
            e = self._entry(key)
            if e.get("managed"):
                out.append(_render_entry(key, e["value"]))
            else:
                out.append(e["raw"])
        out.append("---")
        return "\n".join(out) + "\n"


def parse_md(text: str) -> tuple[Frontmatter, str]:
    """Split a Markdown string into (Frontmatter, body)."""
    m = _FM_RE.match(text)
    if not m:
        return Frontmatter([]), text
    return Frontmatter.parse(m.group(1)), text[m.end():]


# --------------------------------------------------------------------------- #
# Deterministic field derivation
# --------------------------------------------------------------------------- #

_H1_RE = re.compile(r"^\s{0,3}#\s+(.+?)\s*#*\s*$", re.MULTILINE)
# Inline #hashtags: word boundary, not a markdown heading (those are line-start "# ").
_HASHTAG_RE = re.compile(r"(?<!\S)#([A-Za-z][\w/-]+)")
_IMG_RE = re.compile(r"!\[(?P<alt>[^\]]*)\]\((?P<path><[^>]+>|[^)\s]+)(?P<title>\s+\"[^\"]*\")?\)")
_MDLINK_RE = re.compile(r"(?<!!)\[(?P<text>[^\]]+)\]\((?P<path><[^>]+>|[^)\s]+)(?P<title>\s+\"[^\"]*\")?\)")
_WIKILINK_RE = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")


def derive_title(fm: Frontmatter, body: str, stem: str) -> str:
    if fm.get("title"):
        return str(fm.get("title"))
    m = _H1_RE.search(body)
    if m:
        return m.group(1).strip()
    return stem.replace("-", " ").replace("_", " ").strip().title()


def _now_iso() -> str:
    now = _dt.datetime.now(tz=_dt.timezone.utc)
    return now.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def derive_generated(fm: Frontmatter, src: Path | None, actor: str) -> dict | None:
    """Build the `generated: { by, at }` provenance mapping (OKF v0.2 §5.2).

    Returns None when the source already carries a `generated` block (leave it
    untouched). Otherwise `at` is taken from a legacy `timestamp` (migration,
    §13.1), else the source file's mtime, else now."""
    if fm.has("generated"):
        return None
    at = fm.get("timestamp")
    if at:
        at = str(at)
    elif src and src.exists():
        mtime = _dt.datetime.fromtimestamp(src.stat().st_mtime, tz=_dt.timezone.utc)
        at = mtime.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    else:
        at = _now_iso()
    return {"by": actor, "at": at}


def extract_tags(fm: Frontmatter, body: str) -> list[str]:
    """Existing tags only: frontmatter `tags` + inline #hashtags. Semantic
    tag *suggestion* is the LLM's job, not this function's."""
    tags: list[str] = []
    fm_tags = fm.get("tags")
    if isinstance(fm_tags, list):
        tags.extend(str(t).lstrip("#") for t in fm_tags)
    elif isinstance(fm_tags, str) and fm_tags.strip():
        tags.extend(t.strip().lstrip("#") for t in re.split(r"[,\s]+", fm_tags) if t.strip())
    tags.extend(_HASHTAG_RE.findall(body))
    # Normalise + dedupe, preserving first-seen order.
    seen, out = set(), []
    for t in tags:
        norm = t.strip().lower()
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def first_sentence(body: str) -> str:
    """First prose sentence of the body, used as a deterministic `description`
    fallback so offline bundles still carry a description."""
    text = re.sub(r"^#.*$", "", body, flags=re.MULTILINE)  # drop headings
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)        # drop images
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""
    m = re.search(r".+?[.!?](?:\s|$)", text)
    sentence = (m.group(0) if m else text).strip()
    return sentence[:200].rstrip()


def slug_from_url(url: str) -> str:
    """Derive a readable slug from a URL: the last meaningful path segment,
    else the host. So https://dejan.ai/blog/grounding/ -> 'grounding'."""
    from urllib.parse import urlparse
    parsed = urlparse(url)
    segments = [s for s in parsed.path.split("/") if s]
    candidate = segments[-1] if segments else parsed.netloc
    return slugify(candidate) or "page"


def slugify(name: str) -> str:
    name = name.strip().lower()
    name = re.sub(r"[^\w\s/-]", "", name)
    name = re.sub(r"[\s_]+", "-", name)
    name = re.sub(r"-+", "-", name).strip("-")
    return name or "concept"


def _clean_path(p: str) -> str:
    """Strip <...> wrapping and any link title from a captured link path."""
    p = p.strip()
    if p.startswith("<") and p.endswith(">"):
        p = p[1:-1]
    return p.strip()


# --------------------------------------------------------------------------- #
# convert
# --------------------------------------------------------------------------- #

def cmd_convert(args) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    actor = args.actor or DEFAULT_ACTOR

    sources: list[Path] = []
    if args.input:
        root = Path(args.input)
        if root.is_dir():
            sources = sorted(p for p in root.rglob("*.md") if p.name not in RESERVED)
        elif root.is_file():
            sources = [root]
        else:
            print(f"error: input not found: {root}", file=sys.stderr)
            return 2
    if args.url:
        # A scraped file is handed in via --scraped; --url only records provenance.
        if not args.scraped:
            print("error: --url requires --scraped <file> (the scraped markdown)", file=sys.stderr)
            return 2
        sources = [Path(args.scraped)]

    if not sources:
        print("error: no .md sources found", file=sys.stderr)
        return 2

    # First pass: assign a unique slug to every source so links can resolve.
    # Seed `used` with concepts already in the bundle so incremental ingestion
    # (e.g. repeated `/okf <url>`) never clobbers an existing document.
    slug_for_src: dict[Path, str] = {}
    used: set[str] = {p.stem for p in out.glob("*.md") if p.name not in RESERVED}
    for src in sources:
        # For a scraped URL, slug from the URL (the temp filename is meaningless).
        base = slug_from_url(args.url) if args.url else slugify(src.stem)
        slug = base
        n = 1
        while slug in used:
            n += 1
            slug = f"{base}-{n}"
        used.add(slug)
        slug_for_src[src] = slug

    # Map every plausible link target (stem, relative path) to its slug.
    target_to_slug: dict[str, str] = {}
    for src, slug in slug_for_src.items():
        target_to_slug[src.stem.lower()] = slug
        target_to_slug[src.name.lower()] = slug
        target_to_slug[str(src).lower()] = slug

    gaps = []
    for src in sources:
        slug = slug_for_src[src]
        text = src.read_text(encoding="utf-8")
        fm, body = parse_md(text)

        title = derive_title(fm, body, src.stem)
        generated = derive_generated(fm, src, actor)
        resource = fm.get("resource") or (args.url if args.url else None)
        tags = extract_tags(fm, body)

        body = _relocate_images(body, src, out, slug)
        body = _rewrite_links(body, target_to_slug)

        fm.set("title", title)
        if generated is not None:
            fm.set("generated", generated)
            fm.pop("timestamp")  # superseded by generated.at (OKF v0.2 §13.1)
        if resource:
            fm.set("resource", resource)
        # For a scraped URL, record first-class provenance (OKF v0.2 §5.1).
        if args.url and not fm.has("sources"):
            fm.set("sources", [{"id": slug, "resource": args.url, "title": title}])
        if tags:
            fm.set("tags", tags)

        missing = []
        if not str(fm.get("type", "")).strip():
            missing.append("type")
        if not str(fm.get("description", "")).strip():
            missing.append("description")
        if not tags:
            missing.append("tags")

        (out / f"{slug}.md").write_text(fm.render() + body, encoding="utf-8")

        if missing:
            excerpt = re.sub(r"\s+", " ", body).strip()[:1200]
            gaps.append({
                "slug": slug,
                "source": str(src),
                "title": title,
                "existing_tags": tags,
                "missing": missing,
                "body_excerpt": excerpt,
            })

    gaps_path = out / "_okf_gaps.json"
    gaps_path.write_text(json.dumps(gaps, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"converted {len(sources)} document(s) -> {out}")
    print(f"gaps needing enrichment: {len(gaps)} (see {gaps_path})")
    return 0


def _relocate_images(body: str, src: Path, out: Path, slug: str) -> str:
    """Copy each LOCAL image referenced by the doc into out/<slug>/ keeping its
    original filename, and rewrite the link to <slug>/<filename>. Remote
    (http/https) images are left untouched."""
    src_dir = src.parent

    def repl(m: re.Match) -> str:
        raw = _clean_path(m.group("path"))
        if raw.startswith(("http://", "https://", "data:")):
            return m.group(0)
        img_src = (src_dir / raw).resolve()
        if not img_src.exists():
            return m.group(0)  # tolerate missing images
        dest_dir = out / slug
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / img_src.name
        shutil.copy2(img_src, dest)
        alt = m.group("alt")
        return f"![{alt}]({slug}/{img_src.name})"

    return _IMG_RE.sub(repl, body)


def _rewrite_links(body: str, target_to_slug: dict[str, str]) -> str:
    """Rewrite inter-document links (markdown + wikilinks) to bundle-relative
    `/slug.md`. Non-doc links (anchors, http, images) are left as-is. Unknown
    targets are kept verbatim — broken links are tolerated by OKF consumers."""

    def resolve(target: str) -> str | None:
        t = target.strip().lower()
        for key in (t, t.removesuffix(".md"), Path(t).name, Path(t).stem):
            if key in target_to_slug:
                return target_to_slug[key]
        return None

    def md_repl(m: re.Match) -> str:
        path = _clean_path(m.group("path"))
        if path.startswith(("http://", "https://", "#", "mailto:", "/")):
            return m.group(0)
        if not (path.endswith(".md") or "." not in Path(path).name):
            return m.group(0)
        slug = resolve(path)
        if slug is None:
            return m.group(0)
        return f"[{m.group('text')}](/{slug}.md)"

    def wiki_repl(m: re.Match) -> str:
        target, label = m.group(1), m.group(2)
        slug = resolve(target)
        text = label or target
        if slug is None:
            return text  # drop the wiki syntax, keep readable text
        return f"[{text}](/{slug}.md)"

    body = _MDLINK_RE.sub(md_repl, body)
    body = _WIKILINK_RE.sub(wiki_repl, body)
    return body


# --------------------------------------------------------------------------- #
# finalize
# --------------------------------------------------------------------------- #

def cmd_finalize(args) -> int:
    bundle = Path(args.bundle)
    enrichment: dict[str, dict] = {}
    if args.enrichment:
        enrichment = json.loads(Path(args.enrichment).read_text(encoding="utf-8"))

    concepts = []
    for md in sorted(bundle.glob("*.md")):
        if md.name in RESERVED:
            continue
        fm, body = parse_md(md.read_text(encoding="utf-8"))
        slug = md.stem
        enr = enrichment.get(slug, {})

        # Only fill EMPTY fields — never overwrite what the source already had,
        # and never touch unmanaged keys (e.g. hand-authored `verified`).
        if not str(fm.get("type", "")).strip():
            fm.set("type", enr.get("type") or args.default_type)
        if not str(fm.get("description", "")).strip():
            # Prefer the LLM's description; otherwise derive a deterministic one.
            fm.set("description", (
                enr.get("description")
                or first_sentence(body)
                or str(fm.get("title", slug))
            ))
        existing_tags = fm.get("tags") if isinstance(fm.get("tags"), list) else []
        merged_tags = list(dict.fromkeys(
            [str(t).lower() for t in existing_tags] +
            [str(t).lower() for t in enr.get("tags", [])]
        ))
        if merged_tags:
            fm.set("tags", merged_tags)

        md.write_text(fm.render() + body, encoding="utf-8")
        concepts.append({
            "slug": slug,
            "title": fm.get("title", slug),
            "type": fm.get("type", ""),
            "tags": fm.get("tags", []) if isinstance(fm.get("tags"), list) else [],
        })

    _write_index(bundle, concepts)

    gaps = bundle / "_okf_gaps.json"
    if gaps.exists() and not args.keep_gaps:
        gaps.unlink()

    ok = _validate(bundle, verbose=False)
    print(f"finalized {len(concepts)} concept(s); index.md written")
    if not ok:
        print("warning: bundle is NOT conformant (see `validate`)", file=sys.stderr)
        return 1
    print("bundle is conformant")
    return 0


def _write_index(bundle: Path, concepts: list[dict]) -> None:
    """Generate index.md grouped by tag — the primary navigation axis for a
    flat bundle. Concepts with no tags fall under 'Untagged'. The bundle-root
    index.md is the one place OKF permits frontmatter, used to declare
    `okf_version` (OKF v0.2 §8, §12)."""
    by_tag: dict[str, list[dict]] = {}
    for c in concepts:
        tags = c["tags"] or ["untagged"]
        for t in tags:
            by_tag.setdefault(str(t), []).append(c)

    lines = ["---", f'okf_version: "{OKF_VERSION}"', "---", "",
             "# Knowledge Bundle", "",
             f"{len(concepts)} concept(s), grouped by tag.", ""]
    for tag in sorted(by_tag):
        lines.append(f"## {tag}")
        lines.append("")
        for c in sorted(by_tag[tag], key=lambda x: str(x["title"]).lower()):
            type_hint = f" — *{c['type']}*" if c["type"] else ""
            lines.append(f"- [{c['title']}](/{c['slug']}.md){type_hint}")
        lines.append("")
    (bundle / "index.md").write_text("\n".join(lines), encoding="utf-8")


# --------------------------------------------------------------------------- #
# validate
# --------------------------------------------------------------------------- #

def cmd_validate(args) -> int:
    ok = _validate(Path(args.bundle), verbose=True)
    return 0 if ok else 1


def _validate(bundle: Path, verbose: bool) -> bool:
    failures = []  # (filename, [missing fields])
    for md in sorted(bundle.glob("*.md")):
        if md.name in RESERVED:
            continue
        fm, _ = parse_md(md.read_text(encoding="utf-8"))
        missing = [k for k in REQUIRED if not str(fm.get(k, "")).strip()]
        if missing:
            failures.append((md.name, missing))
    if verbose:
        total = len([m for m in bundle.glob("*.md") if m.name not in RESERVED])
        if failures:
            print(f"NOT conformant: {len(failures)}/{total} document(s) missing required field(s)")
            print(f"(OKF v0.2 §11: {', '.join(REQUIRED)} must be non-empty)")
            for name, missing in failures:
                print(f"  - {name}: missing {', '.join(missing)}")
        else:
            print(f"conformant: all {total} document(s) have {', '.join(REQUIRED)} (OKF v0.2 §11)")
    return not failures


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Convert Markdown into an OKF v0.2 bundle.")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("convert", help="Markdown -> draft bundle + gaps.json")
    c.add_argument("--input", help="folder of .md files, or a single .md file")
    c.add_argument("--url", help="source URL (provenance for a scraped doc)")
    c.add_argument("--scraped", help="path to the scraped markdown for --url")
    c.add_argument("--out", required=True, help="output bundle directory")
    c.add_argument("--actor", help=f"actor for generated.by (default {DEFAULT_ACTOR}); "
                                    "use human:<id> or <producer>/<version>")
    c.set_defaults(func=cmd_convert)

    f = sub.add_parser("finalize", help="merge enrichment, build index, validate")
    f.add_argument("--bundle", required=True)
    f.add_argument("--enrichment", help="JSON of {slug: {type, description, tags}}")
    f.add_argument("--default-type", default="Document",
                   help="type to use when no enrichment is supplied (offline mode)")
    f.add_argument("--keep-gaps", action="store_true", help="keep _okf_gaps.json")
    f.set_defaults(func=cmd_finalize)

    v = sub.add_parser("validate", help="conformance check")
    v.add_argument("--bundle", required=True)
    v.set_defaults(func=cmd_validate)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
