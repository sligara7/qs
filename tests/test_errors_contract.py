"""Contract test for qs.errors: one catalogue, and the documentation generated from it."""

from __future__ import annotations

from pathlib import Path

from qs.errors import CATALOGUE, ErrorCode, ErrorInfo, render_markdown

ROOT = Path(__file__).resolve().parent.parent


def test_every_code_has_one_entry_with_a_remedy() -> None:
    assert set(CATALOGUE) == set(ErrorCode), "every code needs a catalogue entry"
    for code, info in CATALOGUE.items():
        assert isinstance(info, ErrorInfo) and info.code is code
        assert code.startswith("QS-") and info.title and info.meaning and info.remedy, code


def test_the_docs_are_generated_from_the_catalogue() -> None:
    assert (ROOT / "docs" / "errors.md").read_text() == render_markdown(), (
        "docs/errors.md is stale: run `python -m qs.errors > docs/errors.md`"
    )
