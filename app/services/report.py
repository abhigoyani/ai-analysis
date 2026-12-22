"""Turn the workflow's raw LLM output into a stored, citation-checked report, and render it."""

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markdown_it import MarkdownIt

from app.schemas import ReportContent, Source

_templates = Environment(
    loader=FileSystemLoader(Path(__file__).parent.parent / "templates"),
    autoescape=select_autoescape(["html.j2"]),
    trim_blocks=True,
    lstrip_blocks=True,
)
_templates.filters["cell"] = lambda text: " ".join(str(text).split()).replace("|", "\\|")
# Raw HTML is disabled: report text originates from scraped pages via the LLM.
_markdown = MarkdownIt("commonmark", {"html": False}).enable("table")


def build_stored_report(
    raw_report: dict[str, Any],
    sources: list[Source],
    model: str | None,
    research_notes: list[str],
) -> dict[str, Any]:
    """Validate the LLM output against the contract and check every citation.

    Raises pydantic.ValidationError if the output does not match `ReportContent`.
    """
    content = ReportContent.model_validate(raw_report).model_dump()
    citation_check = check_citations(content, {s.id for s in sources})
    return {
        "content": content,
        "sources": [s.model_dump() for s in sources],
        "citation_check": citation_check,
        "research_notes": research_notes,
        "model": model,
        "generated_at": datetime.now(UTC).isoformat(),
    }


def check_citations(node: Any, known_ids: set[str]) -> dict[str, Any]:
    """Drop citations to sources that were never collected, in place.

    A claim marked `sourced` that is left without a valid source becomes `unverified`,
    so the reader can tell it was not backed by collected evidence.
    """
    dropped: list[str] = []
    downgraded = 0

    def walk(value: Any) -> None:
        nonlocal downgraded
        if isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            if isinstance(value.get("source_ids"), list):
                valid = [sid for sid in value["source_ids"] if sid in known_ids]
                dropped.extend(sid for sid in value["source_ids"] if sid not in known_ids)
                value["source_ids"] = valid
                if value.get("basis") == "sourced" and not valid:
                    value["basis"] = "unverified"
                    downgraded += 1
            for child in value.values():
                walk(child)

    walk(node)
    return {"dropped_source_ids": sorted(set(dropped)), "claims_downgraded": downgraded}


_SOURCE_REF = re.compile(r"\bS\d+\b")


def cited_source_ids(node: Any) -> set[str]:
    """Every source id the report content actually cites."""
    if isinstance(node, list):
        return set().union(*(cited_source_ids(item) for item in node))
    if isinstance(node, dict):
        own = set(node.get("source_ids") or [])
        return own.union(*(cited_source_ids(child) for child in node.values()))
    return set()


def render_markdown(report: dict[str, Any], title: str) -> str:
    sources = {s["id"]: s for s in report["sources"]}
    cited = cited_source_ids(report["content"])
    # Limitations are free text but often name sources ("S5 is a third-party estimate").
    for note in report["content"].get("limitations", []):
        cited.update(_SOURCE_REF.findall(note))
    # The reader sees only the sources the analysis relies on; the full collected set stays
    # in the JSON report for auditing.
    cited_sources = [s for s in report["sources"] if s["id"] in cited]
    return _templates.get_template("report.md.j2").render(
        title=title,
        report=report,
        c=report["content"],
        sources=sources,
        cited_sources=cited_sources,
        uncited_count=len(report["sources"]) - len(cited_sources),
    )


def render_html(report: dict[str, Any], title: str) -> str:
    body = _markdown.render(render_markdown(report, title))
    return _templates.get_template("report.html.j2").render(title=title, body=body)


def report_title(request: dict[str, Any]) -> str:
    names = [c["name"] for c in request["competitors"]]
    return f"Competitive analysis: {request['company']['name']} vs {names[0]} and {names[1]}"
