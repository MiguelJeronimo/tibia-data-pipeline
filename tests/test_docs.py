from pathlib import Path

from tibia_pipeline.er import mermaid

README = Path(__file__).resolve().parents[1] / "README.md"


def test_readme_er_diagrams_are_up_to_date():
    text = README.read_text(encoding="utf-8")
    for diagram in (mermaid(), mermaid(keys_only=True)):
        assert f"```mermaid\n{diagram}```" in text, "regenera con: python -m tibia_pipeline er [--keys-only]"
