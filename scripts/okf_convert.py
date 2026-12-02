#!/usr/bin/env python3
"""okf_convert.py — deterministic engine for converting Markdown into an
Open Knowledge Format (OKF) v0.3 bundle.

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

OKF v0.3 notes (see references/okf-spec-v0.3.md):
  - A `.md` file is a concept only when its frontmatter has a non-empty `type`
    (§3.2). A file without one is skipped by consumers; it does not break
    conformance (§11.1). `finalize` still gives every converted document a
    `type`, so each one becomes a concept.
  - Every timestamp is an RFC 3339 date-time with an offset, or a date (§5).
    A legacy `timestamp` in one of those forms is migrated into
    `generated.at`; one without an offset is left in place, because the
    converter cannot know its time zone.
  - The bundle-root `index.md` carries the bundle metadata (`okf_version`,
    `title`, `description`, `license`, §8.1). Regenerating it keeps the
    frontmatter that is already there.
  - Unchanged values are not re-serialized (§4), and unknown keys are kept.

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
# Emission order: `okf_version` (root index.md only), the recommended concept
# keys, then any custom keys (preserved).
RECOMMENDED_ORDER = [
    "okf_version",
    "type", "title", "description", "resource", "tags",
    "status", "superseded_by", "stale_after", "sources", "generated", "verified",
]
# The actor recorded in `generated.by` when converting (OKF v0.3 §7 convention:
# `<producer>/<version>`). Override with `convert --actor`.
DEFAULT_ACTOR = "okf-convert/0.3"
OKF_VERSION = "0.3"
STATUSES = ("draft", "stable", "deprecated")
# OKF v0.3 §5: the two RFC 3339 forms a timestamp may have.
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$")


# --------------------------------------------------------------------------- #
# Frontmatter: a structure-preserving model (minimal YAML, no dependency)
# --------------------------------------------------------------------------- #
# The tool patches only the keys it manages and re-emits every other key
# verbatim. That keeps hand-authored nested trust blocks (`verified`,
# `sources`, an Attested Computation's `executor`/`attester`/`parameters`)
# losslessly intact across convert -> finalize, without reimplementing YAML.

# The block starts at a first line that is exactly `---` and ends at the next
# such line (OKF v0.3 §4).
_FM_RE = re.compile(r"^---[ \t]*\n(.*?\n)?---[ \t]*(?:\n|$)", re.DOTALL)
_COMPLEX = object()  # sentinel: value is nested; preserve its raw text verbatim
# A flow scalar must be quoted if it could confuse a YAML reader inside `{...}`.
_FLOW_QUOTE_RE = re.compile(r"[,\{\}\[\]]")
# Plain scalars that YAML would read as a number, a boolean, null, or a
# timestamp instead of as text. OKF v0.3 §4 asks producers to quote them.
_AMBIGUOUS_RE = re.compile(
    r"^(?:[-+]?(?:\d[\d_]*)?\.?\d+(?:e[-+]?\d+)?|0x[0-9a-f]+|0o[0-7]+"
    r"|[-+]?\.inf|\.nan|true|false|null|yes|no|on|off|~"
    r"|\d{4}-\d{2}-\d{2}(?:[t ].*)?)$", re.IGNORECASE)


def _coerce(value: str):
    """Strip matching quotes from a scalar; leave everything else as text."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        if value[0] == '"':
            return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) == "n" else m.group(1),
                          value[1:-1])
        return value[1:-1].replace("''", "'")
    return value


def _quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _needs_quote(s: str) -> bool:
    return (
        s == "" or s.strip() != s or "\n" in s
        or s[0] in "[]{}>|*&!%@`\"'#,"
        or s in {"-", "?"} or s.startswith(("- ", "? "))
        or ": " in s or s.endswith(":") or " #" in s
        or bool(_AMBIGUOUS_RE.match(s))
    )


def _emit_scalar(v) -> str:
    """Emit a top-level plain scalar, quoting only when YAML would misread it."""
    s = str(v)
    return _quote(s) if _needs_quote(s) else s


def _emit_flow(v) -> str:
    """Emit a scalar inside a flow mapping/sequence (`{ ... }` / `[ ... ]`),
    where `,`, braces and brackets also terminate a plain scalar."""
    s = str(v)
    return _quote(s) if _needs_quote(s) or _FLOW_QUOTE_RE.search(s) else s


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
        rendered = ", ".join(_emit_flow(x) for x in value)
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
    nonblank = [ln for ln in cont_lines if ln.strip() and not ln.lstrip().startswith("#")]
    if not nonblank:
        return ""
    for ln in nonblank:
        s = ln.lstrip()
        if not s.startswith("- "):
            return _COMPLEX  # indented mapping / nested block -> preserve verbatim
        item = s[2:].strip()
        if not item or item[0] in "{[" or ": " in item:
            return _COMPLEX
    return [_coerce(ln.lstrip()[2:]) for ln in nonblank]


class Frontmatter:
    """Ordered, structure-preserving frontmatter. Reads are shallow; unmanaged
    keys keep their exact source text and are re-emitted unchanged."""

    def __init__(self, entries: list[dict], preamble: list[str] | None = None,
                 duplicates: list[str] | None = None):
        self.entries = entries
        self.preamble = preamble or []
        self.duplicates = duplicates or []  # keys the source wrote more than once

    @classmethod
    def parse(cls, block: str) -> Frontmatter:
        lines = block.split("\n")
        i, n = 0, len(lines)
        preamble: list[str] = []
        duplicates: list[str] = []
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
            entry = {
                "key": key,
                "raw": "\n".join(raw),
                "value": _shallow_value(key_line, raw[1:]),
                "managed": False,
            }
            # Keys must be unique (OKF v0.3 §4). Keep the last value, as YAML
            # loaders do, so the output never repeats a key.
            if any(e["key"] == key for e in entries):
                duplicates.append(key)
                entries = [e for e in entries if e["key"] != key]
            entries.append(entry)
        return cls(entries, preamble, duplicates)

    def raw(self, key: str) -> str:
        """The source text of an entry (empty when absent or set by the tool)."""
        e = self._entry(key)
        return (e.get("raw") or "") if e else ""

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
    return Frontmatter.parse((m.group(1) or "\n")[:-1]), text[m.end():]


# --------------------------------------------------------------------------- #
# Deterministic field derivation
# --------------------------------------------------------------------------- #

_H1_RE = re.compile(r"^\s{0,3}#\s+(.+?)\s*#*\s*$", re.MULTILINE)
# Inline #hashtags: word boundary, not a markdown heading (those are line-start "# ").
_HASHTAG_RE = re.compile(r"(?<!\S)#([A-Za-z][\w/-]+)")
_IMG_RE = re.compile(r"!\[(?P<alt>[^\]]*)\]\((?P<path><[^>]+>|[^)\s]+)(?P<title>\s+\"[^\"]*\")?\)")
_MDLINK_RE = re.compile(
    r"(?<!!)\[(?P<text>[^\]]+)\]\((?P<path><[^>]+>|[^)\s]+)(?P<title>\s+\"[^\"]*\")?\)")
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


def normalise_timestamp(value) -> str | None:
    """Return `value` in one of the two forms OKF v0.3 §5 allows (a date-time
    with an offset, or a date), or None when it has neither form. A space
    between date and time, as YAML writes it, becomes `T`."""
    s = re.sub(r"^(\d{4}-\d{2}-\d{2})\s+(?=\d{2}:)", r"\1T", str(value).strip())
    return s if _DATE_RE.match(s) or _DATETIME_RE.match(s) else None


def derive_generated(fm: Frontmatter, src: Path | None, actor: str) -> dict | None:
    """Build the `generated: { by, at }` provenance mapping (OKF v0.3 §5.2).

    Returns None when the source already carries a `generated` block (leave it
    untouched). Otherwise `at` is taken from a legacy `timestamp` (v0.1
    migration, Appendix B), else the source file's mtime, else now. A legacy
    `timestamp` without an offset also returns None: the converter cannot know
    its time zone, so the key stays where it is (consumers MAY fall back to
    it) and a warning names the file."""
    if fm.has("generated"):
        return None
    at = fm.get("timestamp")
    if at:
        legacy, at = at, normalise_timestamp(at)
        if at is None:
            print(f"warning: {src}: timestamp {legacy!r} has no UTC offset; "
                  "kept as-is, no `generated` written (add an offset to migrate it)",
                  file=sys.stderr)
            return None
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

        # Set a key only when its value changes: a producer does not
        # re-serialize values it did not change (OKF v0.3 §4).
        if fm.get("title") != title:
            fm.set("title", title)
        if generated is not None:
            fm.set("generated", generated)
            fm.pop("timestamp")  # superseded by generated.at (OKF v0.3 Appendix B)
        if resource and fm.get("resource") != resource:
            fm.set("resource", resource)
        # For a scraped URL, record first-class provenance (OKF v0.3 §5.1).
        if args.url and not fm.has("sources"):
            fm.set("sources", [{"id": slug, "resource": args.url, "title": title}])
        if tags and fm.get("tags") != tags:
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
    # Several files are merged, so enrichment can be written in batches.
    for path in args.enrichment or []:
        enrichment.update(json.loads(Path(path).read_text(encoding="utf-8")))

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
        if merged_tags and merged_tags != existing_tags:
            fm.set("tags", merged_tags)

        md.write_text(fm.render() + body, encoding="utf-8")
        concepts.append({
            "slug": slug,
            "title": fm.get("title", slug),
            "description": fm.get("description", ""),
            "tags": fm.get("tags", []) if isinstance(fm.get("tags"), list) else [],
        })

    _write_index(bundle, concepts, {
        "title": args.title, "description": args.description, "license": args.license,
    })

    gaps = bundle / "_okf_gaps.json"
    if gaps.exists() and not args.keep_gaps:
        gaps.unlink()

    ok, _ = _validate(bundle, verbose=False)
    print(f"finalized {len(concepts)} concept(s); index.md written")
    if not ok:
        print("warning: bundle is NOT conformant (see `validate`)", file=sys.stderr)
        return 1
    print("bundle is conformant")
    return 0


def _write_index(bundle: Path, concepts: list[dict], metadata: dict) -> None:
    """Generate the bundle-root index.md (OKF v0.3 §8): one section per tag,
    the primary navigation axis for a flat bundle. Concepts with no tags fall
    under 'untagged'.

    The frontmatter is the bundle metadata (§8.1). Whatever the existing
    index.md declares is kept; only `okf_version` and the keys passed in
    `metadata` (title, description, license) are set."""
    index = bundle / "index.md"
    fm = parse_md(index.read_text(encoding="utf-8"))[0] if index.exists() else Frontmatter([])
    if fm.get("okf_version") != OKF_VERSION:
        fm.set("okf_version", OKF_VERSION)
    for key, value in metadata.items():
        if value and fm.get(key) != value:
            fm.set(key, value)

    by_tag: dict[str, list[dict]] = {}
    for c in concepts:
        tags = c["tags"] or ["untagged"]
        for t in tags:
            by_tag.setdefault(str(t), []).append(c)

    lines: list[str] = []
    for tag in sorted(by_tag):
        lines += [f"# {tag}", ""]
        for c in sorted(by_tag[tag], key=lambda x: str(x["title"]).lower()):
            description = re.sub(r"\s+", " ", str(c["description"])).strip()
            suffix = f" - {description}" if description else ""
            lines.append(f"* [{c['title']}](/{c['slug']}.md){suffix}")
        lines.append("")
    index.write_text(fm.render() + "\n" + "\n".join(lines), encoding="utf-8")


# --------------------------------------------------------------------------- #
# validate
# --------------------------------------------------------------------------- #

def cmd_validate(args) -> int:
    ok, warnings = _validate(Path(args.bundle), verbose=True)
    return 0 if ok and not (args.strict and warnings) else 1


def _validate(bundle: Path, verbose: bool) -> tuple[bool, int]:
    """Check a bundle against OKF v0.3. Returns (conformant, warning count).

    Errors are conformance failures (§11.1): a frontmatter block that does not
    close or repeats a key, and a reserved file that breaks §8 or §9. Warnings
    are shapes that consumers ignore or read differently: a file that is not a
    concept (§3.2), a malformed timestamp, an unknown `status`.

    The built-in frontmatter reader is shallow. It does not prove that a block
    is valid YAML; the upstream validator (which needs PyYAML) does."""
    errors: list[str] = []
    warnings: list[str] = []
    concepts = 0
    files = sorted(
        p for p in bundle.rglob("*.md")
        if not any(part.startswith(".") for part in p.relative_to(bundle).parts)
    )
    for md in files:
        rel = md.relative_to(bundle).as_posix()
        text = md.read_text(encoding="utf-8").lstrip("\ufeff").replace("\r\n", "\n")
        has_block = text.startswith("---\n")
        closed = bool(_FM_RE.match(text))
        fm, _ = parse_md(text)

        if md.name == "log.md":
            if has_block:
                errors.append(f"{rel}: log.md has no frontmatter (§9)")
            for line in text.splitlines():
                if line.startswith("## ") and not _DATE_RE.match(line[3:].strip()):
                    errors.append(
                        f"{rel}: date heading {line[3:].strip()!r} must be YYYY-MM-DD (§9)")
            continue
        if md.name == "index.md" and md.parent != bundle:
            if has_block:
                errors.append(f"{rel}: an index.md below the bundle root has no frontmatter (§8)")
            continue
        if has_block and not closed:
            errors.append(f"{rel}: the frontmatter block has no closing --- line (§4)")
            continue
        for key in fm.duplicates:
            errors.append(f"{rel}: frontmatter repeats the key {key!r} (§4)")
        if md.name == "index.md":
            if not str(fm.get("okf_version", "")).strip():
                warnings.append(
                    f'{rel}: add okf_version: "{OKF_VERSION}" to the root index.md (§8.1)')
            continue

        if not str(fm.get("type", "")).strip():
            warnings.append(f"{rel}: not a concept: no frontmatter with a non-empty type (§3.2)")
            continue
        concepts += 1
        status = fm.get("status")
        if status and status not in STATUSES:
            warnings.append(f"{rel}: status {status!r} is not draft, stable, or deprecated; "
                            "consumers treat the concept as not current (§5.4)")
        if fm.has("superseded_by") and status != "deprecated":
            warnings.append(
                f"{rel}: superseded_by has a meaning only with status: deprecated (§5.4)")
        stamps = {"stale_after": fm.get("stale_after")}
        at = re.search(r"\bat:\s*[\"']?([^\"',}\s]+(?: \d{2}:[^\"',}\s]+)?)", fm.raw("generated"))
        if at:
            stamps["generated.at"] = at.group(1)
        for field, value in stamps.items():
            if value and normalise_timestamp(value) != str(value):
                warnings.append(f"{rel}: {field} {value!r} is not an RFC 3339 date-time with an "
                                "offset or a date (§5)")
        if fm.has("timestamp") and not fm.has("generated"):
            warnings.append(f"{rel}: legacy timestamp without generated; consumers MAY fall back "
                            "to it (Appendix B)")

    if not (bundle / "index.md").is_file():
        warnings.append(
            f'index.md: add a bundle-root index.md with okf_version: "{OKF_VERSION}" (§8.1)')

    if verbose:
        for line in errors:
            print(f"error: {line}")
        for line in warnings:
            print(f"warning: {line}")
        verdict = "conformant" if not errors else "NOT conformant"
        print(f"{len(files)} file(s) checked, {concepts} concept(s): {len(errors)} error(s), "
              f"{len(warnings)} warning(s). The bundle is {verdict} (OKF v{OKF_VERSION} §11).")
    return not errors, len(warnings)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Convert Markdown into an OKF v0.3 bundle.")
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
    f.add_argument("--enrichment", nargs="+", metavar="JSON",
                   help="one or more JSON files of {slug: {type, description, tags}}")
    f.add_argument("--default-type", default="Document",
                   help="type to use when no enrichment is supplied (offline mode)")
    f.add_argument("--keep-gaps", action="store_true", help="keep _okf_gaps.json")
    f.add_argument("--title", help="bundle title for the root index.md (OKF v0.3 §8.1)")
    f.add_argument("--description",
                   help="one sentence on the bundle's scope and when to use it (§8.1)")
    f.add_argument("--license", help="SPDX expression or in-bundle path of the licence (§8.1)")
    f.set_defaults(func=cmd_finalize)

    v = sub.add_parser("validate", help="conformance check")
    v.add_argument("--bundle", required=True)
    v.add_argument("--strict", action="store_true", help="also exit 1 on warnings")
    v.set_defaults(func=cmd_validate)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
