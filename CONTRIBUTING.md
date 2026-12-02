# Contributing

Issues and pull requests are welcome.

## Setup

The converter is a single script that uses only the Python standard library
(3.10 or later). The tests and the linter need three packages:

```bash
pip install -r requirements-dev.txt
```

## Before you open a pull request

```bash
pytest -v
ruff check .
```

CI runs both on Python 3.10 and 3.13.

## How the tests work

`tests/test_okf_convert.py` runs the CLI on small fixtures in a temporary
folder and reads the result back with **PyYAML**. That is deliberate: the
converter has its own shallow frontmatter reader, and a test that used it to
check its own output would prove little.

A change to the output needs a test that shows the new output. A bug fix
needs a test that fails without the fix.

## Ground rules

- **No runtime dependencies.** `scripts/okf_convert.py` stays stdlib-only.
- **Deterministic.** The script makes no network calls and calls no model.
  Anything that needs judgement (`type`, `description`, `tags`) goes through
  `_okf_gaps.json` and the enrichment file.
- **Never invent trust signals.** The converter does not write `verified`,
  `stale_after`, or `status`, and it does not guess a time zone.
- **Keep what you do not change.** Unknown keys and nested blocks pass
  through verbatim, and unchanged values are not re-serialized.
- **Follow the spec.** Cite the section of the
  [OKF spec](https://github.com/open-knowledge-format/open-knowledge-format/blob/main/SPEC.md)
  that a behaviour change rests on, and update
  [`references/okf-spec-v0.3.md`](references/okf-spec-v0.3.md) and
  [`CHANGELOG.md`](CHANGELOG.md) with it.

## Checking against upstream

For a second opinion on a bundle, run the upstream validator on it:

```bash
git clone https://github.com/open-knowledge-format/open-knowledge-format
python3 open-knowledge-format/skills/okf-generate/scripts/validate.py ./docs/okf
```
