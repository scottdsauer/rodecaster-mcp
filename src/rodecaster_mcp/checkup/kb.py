"""RØDE best-practice knowledge base (#73, checkup spec addendum).

``best_practices.yaml`` holds our paraphrase of RØDE's user-guide advice, under
the same IDs as ``docs/research/RODE-MANUAL-BEST-PRACTICES.md``. It is loaded
once, at import, into frozen pydantic models: a malformed file fails at startup
and in tests, never mid-checkup.

This module is data only. It never touches the device and unlocks nothing: the
allowlist, dry-run and owner-approval rules in ``safety/`` are unchanged.
"""

from __future__ import annotations

import hashlib
import re
from importlib import resources
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from rodecaster_mcp.model.capabilities import DeviceModel

KbModel = Literal["duo", "pro2"]
Severity = Literal["blocker", "warning", "tip", "info"]
ShowType = Literal["solo", "interview", "call_in", "streaming", "other"]

MODEL_KEYS: dict[DeviceModel, KbModel] = {DeviceModel.DUO: "duo", DeviceModel.PRO2: "pro2"}

GUIDE_URLS: dict[KbModel, str] = {
    "pro2": "https://rode.com/en-us/user-guides/rodecaster-pro-ii",
    "duo": "https://rode.com/en-us/user-guides/rodecaster-duo",
}
"""Front page of each user guide: the citation when an entry has no page URL."""

_ID = re.compile(r"^[A-Z]\d+$")
_RULE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_SEVERITY_ORDER: dict[str, int] = {"blocker": 0, "warning": 1, "tip": 2, "info": 3}


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class KbSource(_Frozen):
    guide: Literal["pro2", "duo", "both"]
    page: str = Field(min_length=1)
    heading: str | None = None
    url: str | None = None

    @field_validator("url")
    @classmethod
    def _rode_https(cls, v: str | None) -> str | None:
        if v is not None and not v.startswith("https://rode.com/"):
            raise ValueError(f"source url must be a https://rode.com/ page, got {v!r}")
        return v

    def url_for(self, model: KbModel) -> str:
        """The page to cite for ``model``: the entry's own URL, else that model's guide.

        A ``both`` entry cites the guide of the model being asked about, so a Duo
        user is never sent to the Pro II guide's front page.
        """
        if self.url is not None:
            return self.url
        return GUIDE_URLS[model if self.guide == "both" else self.guide]

    def citation(self) -> str:
        where = f"{self.page} > {self.heading}" if self.heading else self.page
        guide = {"pro2": "Pro II", "duo": "Duo", "both": "Pro II and Duo"}[self.guide]
        return f"RØDECaster {guide} user guide: {where}"


class KbProfile(_Frozen):
    show_type: tuple[ShowType, ...] = Field(min_length=1)


class KbEntry(_Frozen):
    id: str
    title: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    severity: Severity
    models: tuple[KbModel, ...] = Field(min_length=1)
    profile: KbProfile | None = None
    source: KbSource
    rule: str | None = None
    pending: str | None = None

    @field_validator("id")
    @classmethod
    def _id_format(cls, v: str) -> str:
        if not _ID.match(v):
            raise ValueError(f"entry id must look like G1 or E10, got {v!r}")
        return v

    @field_validator("rule")
    @classmethod
    def _rule_format(cls, v: str | None) -> str | None:
        if v is not None and not _RULE.match(v):
            raise ValueError(f"rule id must be kebab-case, got {v!r}")
        return v

    @field_validator("models")
    @classmethod
    def _models_unique(cls, v: tuple[KbModel, ...]) -> tuple[KbModel, ...]:
        if len(set(v)) != len(v):
            raise ValueError(f"models listed twice: {v}")
        return v

    @model_validator(mode="after")
    def _consistent(self) -> KbEntry:
        if self.pending is not None and self.rule is None:
            raise ValueError(f"{self.id}: pending only makes sense on an entry with a rule")
        if self.source.guide != "both" and self.source.guide not in self.models:
            raise ValueError(f"{self.id}: cites the {self.source.guide} guide but not that model")
        return self

    def applies_to(self, model: KbModel, show_type: ShowType | None = None) -> bool:
        """Whether the entry applies on ``model``. Without a show type, entries
        limited to some show types are still included (nothing is guessed away)."""
        if model not in self.models:
            return False
        if show_type is None or self.profile is None:
            return True
        return show_type in self.profile.show_type

    def to_json(self, model: KbModel) -> dict[str, object]:
        return {
            "id": self.id,
            "title": self.title,
            "summary": self.summary,
            "severity": self.severity,
            "show_types": list(self.profile.show_type) if self.profile else None,
            "source": {
                "guide": self.source.guide,
                "page": self.source.page,
                "heading": self.source.heading,
                "url": self.source.url_for(model),
                "citation": self.source.citation(),
            },
            "rule": self.rule,
            "pending": self.pending,
        }


class KnowledgeBase(_Frozen):
    entries: tuple[KbEntry, ...] = Field(min_length=1)
    version: str
    """Content hash of the YAML file: changes whenever an entry does, so a
    report can say which advice it was built from without a manual bump."""

    @model_validator(mode="after")
    def _unique_ids(self) -> KnowledgeBase:
        seen: set[str] = set()
        for e in self.entries:
            if e.id in seen:
                raise ValueError(f"duplicate knowledge-base id {e.id}")
            seen.add(e.id)
        return self

    def get(self, kb_id: str) -> KbEntry:
        for e in self.entries:
            if e.id == kb_id:
                return e
        raise KeyError(f"no knowledge-base entry {kb_id!r}")

    def for_model(self, model: KbModel, show_type: ShowType | None = None) -> list[KbEntry]:
        """Entries for ``model``, most severe first, in file order within a severity."""
        hits = [e for e in self.entries if e.applies_to(model, show_type)]
        return sorted(hits, key=lambda e: _SEVERITY_ORDER[e.severity])

    def rule_ids(self) -> frozenset[str]:
        return frozenset(e.rule for e in self.entries if e.rule is not None)


def parse(text: str) -> KnowledgeBase:
    """Validate a knowledge-base document. Raises on any schema error."""
    doc = yaml.safe_load(text)
    if not isinstance(doc, dict) or set(doc) != {"entries"}:
        raise ValueError("knowledge base must be a mapping with exactly one key, 'entries'")
    version = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    return KnowledgeBase.model_validate({"entries": doc["entries"], "version": version})


def _load() -> KnowledgeBase:
    text = (
        resources.files("rodecaster_mcp.checkup")
        .joinpath("best_practices.yaml")
        .read_text(encoding="utf-8")
    )
    return parse(text)


KB: KnowledgeBase = _load()
"""The shipped knowledge base, validated at import."""


def model_key(name: str) -> KbModel:
    """``duo`` / ``pro2`` (or a full model name such as "RØDECaster Duo") to a key."""
    key = name.strip().lower()
    for model, k in MODEL_KEYS.items():
        if key in (k, model.value.lower(), model.name.lower()):
            return k
    raise ValueError(f"unknown model {name!r}: use 'duo' or 'pro2'")
