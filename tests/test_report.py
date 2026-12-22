from app.schemas import ReportContent, Source
from app.services.report import build_stored_report, render_html, render_markdown
from tests.conftest import sample_report

SOURCES = [Source(id="S1", url="https://acme.example/pricing", title="Pricing", company="Acme")]


def test_unknown_citations_are_dropped_and_claim_downgraded():
    stored = build_stored_report(sample_report(), SOURCES, "m", [])
    differentiator = stored["content"]["key_differentiators"][0]
    assert differentiator["basis"] == "unverified"
    assert differentiator["source_ids"] == []
    assert stored["citation_check"] == {
        "dropped_source_ids": ["S42", "S99"],
        "claims_downgraded": 1,
    }
    # Recommendations keep their valid references and lose the unknown ones.
    assert stored["content"]["recommendations"][0]["source_ids"] == ["S1"]


def test_rendered_report_links_sources_and_labels_interpretation():
    stored = build_stored_report(sample_report(), SOURCES, "m", ["Rival Two pricing page blocked"])
    markdown = render_markdown(stored, "Title")
    assert "[[S1]](<https://acme.example/pricing>)" in markdown
    assert "*(AI interpretation)*" in markdown
    assert "*(unverified: no valid source)*" in markdown
    assert "Rival Two pricing page blocked" in markdown
    assert "| **Pricing & packaging** |" in markdown
    assert "**[HIGH] Lead with price**: x [[S1]]" in markdown


def test_unavailable_claims_are_labelled_as_not_collected():
    report = sample_report()
    report["threats"] = [{"text": "Rival pricing", "basis": "unavailable", "source_ids": []}]
    markdown = render_markdown(build_stored_report(report, SOURCES, "m", []), "Title")
    assert "Rival pricing *(not found in collected sources)*" in markdown
    assert "not publicly available" not in markdown


def test_sources_section_lists_only_cited_sources():
    sources = SOURCES + [
        Source(id="S2", url="https://news.example/unrelated", title="Unrelated", kind="news")
    ]
    markdown = render_markdown(build_stored_report(sample_report(), sources, "m", []), "Title")
    sources_section = markdown.split("## Sources", 1)[1]
    assert "**S1**" in sources_section
    assert "Unrelated" not in sources_section
    assert "1 further collected source was not cited" in sources_section


def test_sources_named_in_limitations_are_listed():
    report = sample_report()
    report["limitations"] = ["S2 is an unrelated news item and was ignored."]
    sources = SOURCES + [Source(id="S2", url="https://news.example/x", title="X", kind="news")]
    markdown = render_markdown(build_stored_report(report, sources, "m", []), "Title")
    assert "**S2**" in markdown.split("## Sources", 1)[1]


def test_html_render_does_not_pass_through_raw_html():
    report = sample_report()
    report["executive_summary"] = '<script>alert("x")</script>'
    html = render_html(build_stored_report(report, SOURCES, "m", []), "<b>Title</b>")
    assert "<script>" not in html
    assert "<b>Title</b>" not in html
    assert "<table>" in html


def test_report_schema_fits_structured_output_rules():
    """Structured outputs need closed objects and no numeric/length constraints."""
    schema = ReportContent.model_json_schema()

    def objects(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                yield node
            for value in node.values():
                yield from objects(value)
        elif isinstance(node, list):
            for value in node:
                yield from objects(value)

    for obj in objects(schema):
        assert obj.get("additionalProperties") is False
        assert set(obj["required"]) == set(obj["properties"])
    for banned in ("minLength", "maxLength", "minimum", "maximum", "maxItems"):
        assert banned not in str(schema)
