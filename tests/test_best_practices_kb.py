"""RØDE best-practice knowledge base (#73): schema, sync with the research doc, resource."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from rodecaster_mcp.checkup import kb

RESEARCH_DOC = Path(__file__).parents[1] / "docs/research/RODE-MANUAL-BEST-PRACTICES.md"
_ROW = re.compile(r"^\| ([A-Z]\d+) \|(.*)$")
_MAPPING_ROW = re.compile(r"^\| `([a-z0-9-]+)` \| [^|]* \| ([^|]*) \|$")


def _doc_rows() -> dict[str, str]:
    """Research-doc ID -> severity column (the 4th cell of each guideline row)."""
    rows: dict[str, str] = {}
    for line in RESEARCH_DOC.read_text(encoding="utf-8").splitlines():
        m = _ROW.match(line)
        if m:
            cells = [c.strip() for c in m.group(2).split("|")]
            rows[m.group(1)] = cells[2].split()[0]
    return rows


def _doc_mapping() -> dict[str, set[str]]:
    """Rule id -> research-doc IDs, from the "Mapping to the first rule set" table."""
    text = RESEARCH_DOC.read_text(encoding="utf-8").split("## Mapping to the first rule set")[1]
    out: dict[str, set[str]] = {}
    for line in text.splitlines():
        m = _MAPPING_ROW.match(line)
        if m:
            out[m.group(1)] = set(re.findall(r"[A-Z]\d+", m.group(2)))
    return out


# --- the shipped file -------------------------------------------------------------------------


def test_shipped_kb_loads_and_has_a_content_version() -> None:
    assert len(kb.KB.entries) == 58
    assert re.fullmatch(r"[0-9a-f]{12}", kb.KB.version)


def test_kb_and_research_doc_list_the_same_ids_and_severities() -> None:
    doc = _doc_rows()
    assert {e.id for e in kb.KB.entries} == set(doc)
    for e in kb.KB.entries:
        assert e.severity == doc[e.id], e.id


def test_every_rule_matches_the_research_doc_mapping_both_ways() -> None:
    mapping = _doc_mapping()
    assert mapping, "mapping table not found in the research doc"
    for e in kb.KB.entries:
        if e.rule is not None:
            assert e.rule in mapping, f"{e.id} names unknown rule {e.rule}"
            assert e.id in mapping[e.rule], f"{e.id} isn't listed for {e.rule} in the doc"
    assert kb.KB.rule_ids() == set(mapping), "a mapped rule has no knowledge-base entry"


def test_pending_rules_are_the_unmapped_ones() -> None:
    pending = {e.id: e.pending for e in kb.KB.entries if e.pending}
    assert set(pending) == {"L2", "H4"}


def test_every_citation_is_a_rode_https_page() -> None:
    for e in kb.KB.entries:
        for model in e.models:
            assert e.source.url_for(model).startswith("https://rode.com/en-us/user-guides/")


# --- filtering and citations ----------------------------------------------------------------


def test_duo_only_entries_are_absent_for_pro2() -> None:
    assert "H6" in {e.id for e in kb.KB.for_model("duo")}
    assert "H6" not in {e.id for e in kb.KB.for_model("pro2")}


def test_for_model_is_most_severe_first() -> None:
    order = ["blocker", "warning", "tip", "info"]
    sevs = [order.index(e.severity) for e in kb.KB.for_model("duo")]
    assert sevs == sorted(sevs)
    assert kb.KB.for_model("duo")[0].id == "L1"


def test_show_type_filter_keeps_unscoped_entries() -> None:
    streaming = {e.id for e in kb.KB.for_model("duo", "streaming")}
    solo = {e.id for e in kb.KB.for_model("duo", "solo")}
    assert "E8" in streaming and "E8" not in solo
    assert "C1" not in solo  # call-in only
    assert "L1" in solo and "L1" in streaming  # no profile: always applies
    # Without a show type nothing is filtered away.
    assert len(kb.KB.for_model("duo")) == len([e for e in kb.KB.entries if "duo" in e.models])


def test_both_guide_entries_cite_the_asked_models_guide() -> None:
    g1 = kb.KB.get("G1")
    assert g1.source.url_for("duo") == kb.GUIDE_URLS["duo"]
    assert g1.source.url_for("pro2") == kb.GUIDE_URLS["pro2"]
    assert kb.KB.get("R2").source.url_for("duo").endswith("on-the-rodecaster-pro-ii")
    assert kb.KB.get("G1").source.citation() == (
        "RØDECaster Pro II and Duo user guide: Get Started > Setting Microphone Levels"
    )


@pytest.mark.parametrize(
    ("name", "key"),
    [("duo", "duo"), ("PRO2", "pro2"), ("RØDECaster Duo", "duo"), ("RØDECaster Pro II", "pro2")],
)
def test_model_key_accepts_short_and_full_names(name: str, key: str) -> None:
    assert kb.model_key(name) == key


def test_model_key_rejects_unknown() -> None:
    with pytest.raises(ValueError, match="unknown model"):
        kb.model_key("unknown")


# --- schema errors fail at load ---------------------------------------------------------------

_GOOD = """\
entries:
  - id: G1
    title: t
    summary: s
    severity: tip
    models: [duo]
    source: {guide: both, page: Get Started}
    rule: null
"""


def test_minimal_document_parses() -> None:
    base = kb.parse(_GOOD)
    assert base.get("G1").title == "t"


@pytest.mark.parametrize(
    ("change", "match"),
    [
        (("severity: tip", "severity: critical"), "severity"),
        (("models: [duo]", "models: []"), "models"),
        (("models: [duo]", "models: [duo, duo]"), "twice"),
        (("models: [duo]", "models: [pro3]"), "models"),
        (("id: G1", "id: g1"), "G1 or E10"),
        (("rule: null", "rule: Not_Kebab"), "kebab"),
        (("rule: null", "rule: null\n    pending: Q1"), "pending"),
        (("guide: both", "guide: pro2"), "pro2 guide"),
        (("page: Get Started}", "page: Get Started, url: http://example.com/}"), "rode.com"),
        (("rule: null", "rule: null\n    extra: 1"), "extra"),
        (("    title: t\n", ""), "title"),
    ],
)
def test_malformed_entries_are_rejected(change: tuple[str, str], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        kb.parse(_GOOD.replace(*change))


def test_duplicate_ids_are_rejected() -> None:
    entry = _GOOD.split("entries:\n")[1]
    with pytest.raises(ValidationError, match="duplicate"):
        kb.parse(_GOOD + entry)


def test_top_level_must_be_entries_only() -> None:
    with pytest.raises(ValueError, match="exactly one key"):
        kb.parse("version: 1\n" + _GOOD)


def test_version_tracks_content() -> None:
    assert kb.parse(_GOOD).version != kb.parse(_GOOD.replace("title: t", "title: u")).version


def test_entries_are_frozen() -> None:
    with pytest.raises(ValidationError):
        kb.KB.get("G1").title = "changed"  # type: ignore[misc]


# --- resource JSON (handler level; the MCP round trip is in test_mcp_server) -------------------


def test_best_practices_json_shape() -> None:
    from rodecaster_mcp import handlers

    doc = json.loads(handlers.best_practices_json("duo"))
    assert doc["model"] == "duo" and doc["kb_version"] == kb.KB.version
    first = doc["entries"][0]
    assert first["id"] == "L1" and first["rule"] == "in-use-channel-muted"
    assert first["source"]["url"] == kb.GUIDE_URLS["duo"]
    assert "Using the Mute Buttons" in first["source"]["citation"]
