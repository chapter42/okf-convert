"""End-to-end tests for scripts/okf_convert.py.

Each test runs the CLI on a small fixture and reads the result back with
PyYAML, a real YAML parser, so the converter's own shallow frontmatter reader
is not the one judging its output.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "okf_convert.py"
_spec = importlib.util.spec_from_file_location("okf_convert", SCRIPT)
okf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(okf)

DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(Z|[+-]\d{2}:\d{2})$")


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def frontmatter(path: Path) -> dict:
    """Parse a file's frontmatter with PyYAML. Fails on invalid YAML."""
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{path.name} has no frontmatter"
    block = text[4:].split("\n---\n", 1)[0]
    meta = yaml.safe_load(block)
    assert isinstance(meta, dict)
    return meta


def body(path: Path) -> str:
    return path.read_text(encoding="utf-8").split("\n---\n", 1)[1]


def run(*argv: str) -> int:
    return okf.main([str(a) for a in argv])


@pytest.fixture
def src(tmp_path: Path) -> Path:
    root = tmp_path / "src"
    write(root / "img" / "d.png", "x")
    write(root / "alpha.md", '''---
title: "Alpha: the \\"first\\" doc #1"
timestamp: 2026-05-28 22:53:05+00:00
tags: [2024, sales, "yes"]
x-acme-owner: team-a
verified:
  - { by: "human:roy", at: "2026-06-25T09:00:00Z" }
stale_after: 2026-12-31
---
# Alpha

First sentence here. See [beta](beta.md) and [[Gamma Doc|gamma]] and ![d](img/d.png).
''')
    write(root / "beta.md", '''---
type: Reference
description: Beta described.
---
Beta body #topic text.
''')
    write(root / "Gamma Doc.md", "# 2026\n\nNo frontmatter at all.\n")
    return root


@pytest.fixture
def bundle(src: Path, tmp_path: Path) -> Path:
    out = tmp_path / "bundle"
    assert run("convert", "--input", src, "--out", out) == 0
    enrichment = write(tmp_path / "enrich.json", json.dumps({
        "alpha": {"type": "Article", "description": "An alpha: doc", "tags": ["Intro"]},
        "gamma-doc": {"type": "Note", "tags": ["intro"]},
    }))
    assert run("finalize", "--bundle", out, "--enrichment", enrichment,
               "--title", "Test bundle", "--description", "A test: bundle.",
               "--license", "MIT") == 0
    return out


# ---- convert ----------------------------------------------------------------

def test_convert_reports_only_the_missing_fields(src: Path, tmp_path: Path):
    out = tmp_path / "bundle"
    run("convert", "--input", src, "--out", out)
    gaps = {g["slug"]: g["missing"] for g in json.loads((out / "_okf_gaps.json").read_text())}
    assert gaps == {
        "alpha": ["type", "description"],
        "gamma-doc": ["type", "description", "tags"],
    }


def test_every_concept_is_valid_yaml_with_a_type(bundle: Path):
    for name in ("alpha", "beta", "gamma-doc"):
        meta = frontmatter(bundle / f"{name}.md")
        assert isinstance(meta["type"], str) and meta["type"]
        assert isinstance(meta["title"], str)
        assert isinstance(meta["description"], str)
        assert all(isinstance(t, str) for t in meta["tags"])


def test_ambiguous_scalars_stay_strings(bundle: Path):
    alpha = frontmatter(bundle / "alpha.md")
    assert alpha["title"] == 'Alpha: the "first" doc #1'
    assert alpha["description"] == "An alpha: doc"
    assert alpha["tags"] == ["2024", "sales", "yes", "intro"]
    assert frontmatter(bundle / "gamma-doc.md")["title"] == "2026"


def test_legacy_timestamp_becomes_generated(bundle: Path):
    alpha = frontmatter(bundle / "alpha.md")
    assert alpha["generated"] == {"by": "okf-convert/0.3", "at": "2026-05-28T22:53:05+00:00"}
    assert "timestamp" not in alpha


def test_generated_at_is_a_quoted_rfc3339_datetime(bundle: Path):
    at = frontmatter(bundle / "gamma-doc.md")["generated"]["at"]
    assert isinstance(at, str) and DATETIME_RE.match(at)


def test_timestamp_without_offset_is_not_migrated(tmp_path: Path, capsys):
    write(tmp_path / "src" / "naive.md",
          "---\ntype: Note\ntimestamp: 2026-05-28T22:53:05\n---\nBody.\n")
    out = tmp_path / "bundle"
    run("convert", "--input", tmp_path / "src", "--out", out)
    text = (out / "naive.md").read_text()
    assert "timestamp: 2026-05-28T22:53:05" in text
    assert "generated" not in text
    assert "no UTC offset" in capsys.readouterr().err


def test_unknown_and_nested_keys_pass_through_verbatim(bundle: Path):
    text = (bundle / "alpha.md").read_text()
    assert 'verified:\n  - { by: "human:roy", at: "2026-06-25T09:00:00Z" }\n' in text
    assert "x-acme-owner: team-a\n" in text
    assert "stale_after: 2026-12-31\n" in text


def test_trust_signals_are_never_invented(bundle: Path):
    for name in ("beta", "gamma-doc"):
        meta = frontmatter(bundle / f"{name}.md")
        assert not {"verified", "stale_after", "status"} & set(meta)


def test_links_wikilinks_and_images_are_rewritten(bundle: Path):
    text = body(bundle / "alpha.md")
    assert "[beta](/beta.md)" in text
    assert "[gamma](/gamma-doc.md)" in text
    assert "![d](alpha/d.png)" in text
    assert (bundle / "alpha" / "d.png").is_file()


def test_hashtags_become_tags(bundle: Path):
    assert frontmatter(bundle / "beta.md")["tags"] == ["topic"]


def test_source_values_are_not_overwritten_by_enrichment(src: Path, tmp_path: Path):
    out = tmp_path / "bundle"
    run("convert", "--input", src, "--out", out)
    enrichment = write(tmp_path / "e.json", json.dumps(
        {"beta": {"type": "Other", "description": "Replaced."}}))
    run("finalize", "--bundle", out, "--enrichment", enrichment)
    beta = frontmatter(out / "beta.md")
    assert beta["type"] == "Reference"
    assert beta["description"] == "Beta described."


def test_enrichment_can_come_in_several_files(src: Path, tmp_path: Path):
    out = tmp_path / "bundle"
    run("convert", "--input", src, "--out", out)
    one = write(tmp_path / "1.json", json.dumps({"alpha": {"type": "Article"}}))
    two = write(tmp_path / "2.json", json.dumps({"gamma-doc": {"type": "Note"}}))
    assert run("finalize", "--bundle", out, "--enrichment", one, two) == 0
    assert frontmatter(out / "alpha.md")["type"] == "Article"
    assert frontmatter(out / "gamma-doc.md")["type"] == "Note"


def test_duplicate_source_key_is_emitted_once(tmp_path: Path):
    write(tmp_path / "src" / "dup.md", "---\ntype: A\ntype: B\n---\nBody.\n")
    out = tmp_path / "bundle"
    run("convert", "--input", tmp_path / "src", "--out", out)
    text = (out / "dup.md").read_text()
    assert text.count("type:") == 1
    assert frontmatter(out / "dup.md")["type"] == "B"


# ---- url ingest -------------------------------------------------------------

def test_url_ingest_records_resource_and_source(tmp_path: Path):
    scraped = write(tmp_path / "page.md", "# Scraped Page\n\nHello world.\n")
    out = tmp_path / "bundle"
    url = "https://example.com/blog/grounding/"
    assert run("convert", "--url", url, "--scraped", scraped, "--out", out) == 0
    assert run("finalize", "--bundle", out, "--default-type", "Article") == 0
    meta = frontmatter(out / "grounding.md")
    assert meta["resource"] == url
    assert meta["sources"] == [{"id": "grounding", "resource": url, "title": "Scraped Page"}]
    assert meta["description"] == "Hello world."


def test_repeated_ingest_does_not_clobber(tmp_path: Path):
    scraped = write(tmp_path / "page.md", "# Page\n\nText.\n")
    out = tmp_path / "bundle"
    for _ in range(2):
        run("convert", "--url", "https://example.com/a/", "--scraped", scraped, "--out", out)
    assert (out / "a.md").is_file() and (out / "a-2.md").is_file()


# ---- index.md ---------------------------------------------------------------

def test_index_carries_bundle_metadata(bundle: Path):
    assert frontmatter(bundle / "index.md") == {
        "okf_version": "0.3",
        "title": "Test bundle",
        "description": "A test: bundle.",
        "license": "MIT",
    }


def test_index_body_has_tag_sections_with_descriptions(bundle: Path):
    text = body(bundle / "index.md")
    assert "# intro\n\n* [2026](/gamma-doc.md) - No frontmatter at all.\n" in text
    assert "# topic\n\n* [Beta](/beta.md) - Beta described.\n" in text


def test_refinalize_keeps_index_frontmatter_and_updates_version(bundle: Path):
    index = bundle / "index.md"
    index.write_text(index.read_text()
                     .replace('okf_version: "0.3"', 'okf_version: "0.2"')
                     .replace("license: MIT", "license: MIT\nx-acme-team:\n  - a\n  - b"))
    assert run("finalize", "--bundle", bundle) == 0
    assert frontmatter(index) == {
        "okf_version": "0.3",
        "title": "Test bundle",
        "description": "A test: bundle.",
        "license": "MIT",
        "x-acme-team": ["a", "b"],
    }


def test_refinalize_rewrites_nothing(bundle: Path):
    before = {p: p.read_text() for p in bundle.rglob("*.md")}
    assert run("finalize", "--bundle", bundle) == 0
    assert {p: p.read_text() for p in bundle.rglob("*.md")} == before


# ---- validate ---------------------------------------------------------------

def test_converted_bundle_validates_clean(bundle: Path, capsys):
    assert run("validate", "--bundle", bundle, "--strict") == 0
    assert "0 error(s), 0 warning(s)" in capsys.readouterr().out


@pytest.mark.parametrize("path, text, expected", [
    ("dup.md", "---\ntype: A\ntype: B\n---\nx\n", "repeats the key 'type'"),
    ("open.md", "---\ntype: A\nno close\n", "no closing --- line"),
    ("sub/index.md", "---\na: b\n---\n# x\n", "below the bundle root has no frontmatter"),
    ("log.md", "---\na: b\n---\n", "log.md has no frontmatter"),
    ("log.md", "# Log\n\n## May 2026\n", "must be YYYY-MM-DD"),
])
def test_conformance_errors(tmp_path: Path, capsys, path, text, expected):
    write(tmp_path / "index.md", '---\nokf_version: "0.3"\n---\n')
    write(tmp_path / path, text)
    assert run("validate", "--bundle", tmp_path) == 1
    out = capsys.readouterr().out
    assert "1 error(s)" in out and expected in out


@pytest.mark.parametrize("text, expected", [
    ("plain text\n", "not a concept"),
    ("---\n---\nbody\n", "not a concept"),
    ("---\ntype: A\nstatus: retired\n---\n", "status 'retired'"),
    ("---\ntype: A\nsuperseded_by: /b.md\n---\n", "superseded_by has a meaning only"),
    ("---\ntype: A\nstale_after: 2026-12-31T10:00:00\n---\n", "stale_after"),
    ('---\ntype: A\ngenerated: { by: x/1, at: "2026-12-31T10:00:00" }\n---\n', "generated.at"),
])
def test_warnings_do_not_break_conformance(tmp_path: Path, capsys, text, expected):
    write(tmp_path / "index.md", '---\nokf_version: "0.3"\n---\n')
    write(tmp_path / "doc.md", text)
    assert run("validate", "--bundle", tmp_path) == 0
    out = capsys.readouterr().out
    assert "0 error(s), 1 warning(s)" in out and expected in out
    assert run("validate", "--bundle", tmp_path, "--strict") == 1


def test_valid_trust_fields_do_not_warn(tmp_path: Path, capsys):
    write(tmp_path / "index.md", '---\nokf_version: "0.3"\n---\n')
    write(tmp_path / "old.md", '''---
type: Metric
status: deprecated
superseded_by: /new.md
stale_after: "2026-12-31"
generated: { by: "human:roy", at: "2026-06-20T22:53:05+02:00" }
---
''')
    assert run("validate", "--bundle", tmp_path, "--strict") == 0


def test_dot_directories_are_not_part_of_the_bundle(tmp_path: Path):
    write(tmp_path / "index.md", '---\nokf_version: "0.3"\n---\n')
    write(tmp_path / ".obsidian" / "note.md", "---\ntype: A\ntype: B\n---\n")
    assert run("validate", "--bundle", tmp_path, "--strict") == 0
