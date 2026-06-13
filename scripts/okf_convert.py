#!/usr/bin/env python3
"""okf_convert.py — deterministic engine for converting Markdown into an
Open Knowledge Format (OKF) v0.1 bundle.

This script does everything that can be done WITHOUT semantic judgement:
parse frontmatter, derive title/timestamp/resource, extract existing tags,
relocate images into per-document folders, rewrite inter-document links to
bundle-relative paths, generate index.md, and validate conformance.

The one thing it deliberately does NOT do is invent a `type`, write a
`description`, or guess semantic `tags` when the source has none. Those gaps
are emitted to `_okf_gaps.json` for an LLM (Claude, via the skill) to fill,
and merged back in during `finalize`. Run `finalize --default-type` to skip
the LLM step entirely and stay fully offline.

Sub-commands:
    convert   folder/file of .md  -> flat draft bundle + _okf_gaps.json
    finalize  draft bundle + enrichment json -> final frontmatter + index.md + validate
    validate  conformance check only

Stdlib only. A minimal frontmatter parser is built in, so no PyYAML needed.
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
RECOMMENDED_ORDER = ["type", "title", "description", "resource", "tags", "timestamp"]
# SPEC.md prose only mandates `type`, but the official reference implementation
# (okf/src/enrichment_agent/bundle/document.py :: OKFDocument.validate) requires
# all four of these. We validate against the stricter reference behaviour so our
# bundles are accepted by Google's own tooling.
REQUIRED = ["type", "title", "description", "timestamp"]


# --------------------------------------------------------------------------- #
# Frontmatter parsing / emission (minimal YAML, no external dependency)
# --------------------------------------------------------------------------- #

_FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.DOTALL)


def parse_md(text: str) -> tuple[dict, str]:
    """Split a Markdown string into (frontmatter dict, body)."""
    m = _FM_RE.match(text)
    if not m:
        return {}, text
    return _parse_frontmatter(m.group(1)), text[m.end():]


def _parse_frontmatter(raw: str) -> dict:
    """Parse the small subset of YAML used in frontmatter: scalars, inline
    lists `[a, b]`, and block lists (`- item`). Good enough for OKF; unknown
    structure is preserved as a raw string so nothing is silently dropped."""
    fm: dict = {}
    lines = raw.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        if ":" not in line:
            i += 1
            continue
        key, _, rest = line.partition(":")
        key = key.strip()
        rest = rest.strip()
        if rest == "":
            # Possibly a block list on the following indented lines.
            items = []
            j = i + 1
            while j < len(lines) and lines[j].lstrip().startswith("- "):
                items.append(_coerce(lines[j].lstrip()[2:].strip()))
                j += 1
            if items:
                fm[key] = items
                i = j
                continue
            fm[key] = ""
            i += 1
            continue
        if rest.startswith("[") and rest.endswith("]"):
            inner = rest[1:-1].strip()
            fm[key] = [_coerce(x.strip()) for x in inner.split(",") if x.strip()]
        else:
            fm[key] = _coerce(rest)
        i += 1
    return fm


def _coerce(value: str):
    """Strip matching quotes from a scalar; leave everything else as text."""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1]
    return value


def dump_frontmatter(fm: dict) -> str:
    """Emit frontmatter with recommended keys first, then any custom keys, so
    unknown fields are preserved (as the spec requires of consumers)."""
    keys = [k for k in RECOMMENDED_ORDER if k in fm]
    keys += [k for k in fm if k not in RECOMMENDED_ORDER]
    out = ["---"]
    for k in keys:
        v = fm[k]
        if isinstance(v, list):
            rendered = ", ".join(_emit_scalar(x) for x in v)
            out.append(f"{k}: [{rendered}]")
        else:
            out.append(f"{k}: {_emit_scalar(v)}")
    out.append("---")
    return "\n".join(out) + "\n"


def _emit_scalar(v) -> str:
    s = str(v)
    # Quote when the value could confuse a YAML reader.
    if s == "" or s[0] in "[{>|*&!%@`\"'" or ": " in s or s.strip() != s:
        return '"' + s.replace('"', '\\"') + '"'
    return s


# --------------------------------------------------------------------------- #
# Deterministic field derivation
# --------------------------------------------------------------------------- #

_H1_RE = re.compile(r"^\s{0,3}#\s+(.+?)\s*#*\s*$", re.MULTILINE)
# Inline #hashtags: word boundary, not a markdown heading (those are line-start "# ").
_HASHTAG_RE = re.compile(r"(?<!\S)#([A-Za-z][\w/-]+)")
_IMG_RE = re.compile(r"!\[(?P<alt>[^\]]*)\]\((?P<path><[^>]+>|[^)\s]+)(?P<title>\s+\"[^\"]*\")?\)")
_MDLINK_RE = re.compile(r"(?<!!)\[(?P<text>[^\]]+)\]\((?P<path><[^>]+>|[^)\s]+)(?P<title>\s+\"[^\"]*\")?\)")
_WIKILINK_RE = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")


def derive_title(fm: dict, body: str, stem: str) -> str:
    if fm.get("title"):
        return str(fm["title"])
    m = _H1_RE.search(body)
    if m:
        return m.group(1).strip()
    return stem.replace("-", " ").replace("_", " ").strip().title()


def derive_timestamp(fm: dict, src: Path | None) -> str:
    if fm.get("timestamp"):
        return str(fm["timestamp"])
    if src and src.exists():
        mtime = _dt.datetime.fromtimestamp(src.stat().st_mtime, tz=_dt.timezone.utc)
        return mtime.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    now = _dt.datetime.now(tz=_dt.timezone.utc)
    return now.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def extract_tags(fm: dict, body: str) -> list[str]:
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
    fallback so offline bundles still satisfy the reference validator."""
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
        timestamp = derive_timestamp(fm, src)
        resource = fm.get("resource") or (args.url if args.url else None)
        tags = extract_tags(fm, body)

        body = _relocate_images(body, src, out, slug)
        body = _rewrite_links(body, target_to_slug)

        new_fm = dict(fm)  # preserve unknown/custom keys
        new_fm["title"] = title
        new_fm["timestamp"] = timestamp
        if resource:
            new_fm["resource"] = resource
        if tags:
            new_fm["tags"] = tags

        missing = []
        if not str(new_fm.get("type", "")).strip():
            missing.append("type")
        if not str(new_fm.get("description", "")).strip():
            missing.append("description")
        if not tags:
            missing.append("tags")

        (out / f"{slug}.md").write_text(dump_frontmatter(new_fm) + body, encoding="utf-8")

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

        # Only fill EMPTY fields — never overwrite what the source already had.
        if not str(fm.get("type", "")).strip():
            fm["type"] = enr.get("type") or args.default_type
        if not str(fm.get("description", "")).strip():
            # Prefer the LLM's description; otherwise derive a deterministic one
            # so the doc still meets the reference validator's 4-field rule.
            fm["description"] = (
                enr.get("description")
                or first_sentence(body)
                or str(fm.get("title", slug))
            )
        existing_tags = fm.get("tags") if isinstance(fm.get("tags"), list) else []
        merged_tags = list(dict.fromkeys(
            [str(t).lower() for t in existing_tags] +
            [str(t).lower() for t in enr.get("tags", [])]
        ))
        if merged_tags:
            fm["tags"] = merged_tags

        md.write_text(dump_frontmatter(fm) + body, encoding="utf-8")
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
    flat bundle. Concepts with no tags fall under 'Untagged'."""
    by_tag: dict[str, list[dict]] = {}
    for c in concepts:
        tags = c["tags"] or ["untagged"]
        for t in tags:
            by_tag.setdefault(str(t), []).append(c)

    lines = ["# Knowledge Bundle", "",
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
            print(f"(reference rule: {', '.join(REQUIRED)} must all be non-empty)")
            for name, missing in failures:
                print(f"  - {name}: missing {', '.join(missing)}")
        else:
            print(f"conformant: all {total} document(s) have {', '.join(REQUIRED)}")
    return not failures


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Convert Markdown into an OKF v0.1 bundle.")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("convert", help="Markdown -> draft bundle + gaps.json")
    c.add_argument("--input", help="folder of .md files, or a single .md file")
    c.add_argument("--url", help="source URL (provenance for a scraped doc)")
    c.add_argument("--scraped", help="path to the scraped markdown for --url")
    c.add_argument("--out", required=True, help="output bundle directory")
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
