"""Canonical application model (AppModel).

Every stage of the pipeline reads from or writes to these objects. Generators only
read from AppModel, so a new output format is a new renderer, not a new pipeline.
"""
from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class Platform(str, Enum):
    essbase = "essbase"
    epbcs = "epbcs"


class Storage(str, Enum):
    bso = "BSO"
    aso = "ASO"
    hybrid = "hybrid"


class DimType(str, Enum):
    accounts = "accounts"
    time = "time"
    years = "years"
    entity = "entity"
    scenario = "scenario"
    version = "version"
    currency = "currency"
    generic = "generic"
    attribute = "attribute"


class FactSource(str, Enum):
    extracted = "extracted"  # found in the requirement text
    answered = "answered"    # confirmed by the architect / client
    assumed = "assumed"      # checklist default, not yet confirmed
    derived = "derived"      # computed from other facts


# --------------------------------------------------------------------------- inputs

class Sentence(BaseModel):
    id: str
    text: str
    source: str = ""  # input file name


class Requirement(BaseModel):
    id: str
    text: str
    categories: list[str] = Field(default_factory=list)
    source_sentence_ids: list[str] = Field(default_factory=list)
    priority: str = "should"
    status: str = "open"  # open | designed | deferred
    designed_by: list[str] = Field(default_factory=list)  # object paths


class Fact(BaseModel):
    key: str
    value: Any
    source: FactSource
    sentence_ids: list[str] = Field(default_factory=list)
    note: str = ""


class Question(BaseModel):
    key: str
    question: str
    why: str = ""
    default: Any = None
    priority: int = 50  # lower = asked first
    options: list[str] = Field(default_factory=list)


class Decision(BaseModel):
    id: str
    statement: str
    rule_id: str
    requirement_ids: list[str] = Field(default_factory=list)
    fact_keys: list[str] = Field(default_factory=list)
    rationale: str = ""
    source: str = ""  # oracle doc reference or "practice"
    confidence: str = "high"  # high | medium | low (low when it rests on assumed facts)


# --------------------------------------------------------------------------- design

class Member(BaseModel):
    name: str
    parent: Optional[str] = None
    alias: Optional[str] = None
    data_storage: str = "store"  # store | dynamic calc | label only | never share | shared
    consolidation: str = "+"     # + - * / % ~ ^
    account_type: Optional[str] = None  # revenue | expense | asset | liability | equity | saved assumption
    time_balance: Optional[str] = None  # flow | first | balance | average
    skip: Optional[str] = None          # none | missing | zeros | missing and zeros
    variance_reporting: Optional[str] = None  # expense | non-expense
    two_pass: bool = False
    formula: Optional[str] = None
    udas: list[str] = Field(default_factory=list)
    smart_list: Optional[str] = None
    ratio: bool = False
    placeholder: bool = False
    requirement_ids: list[str] = Field(default_factory=list)


class Dimension(BaseModel):
    name: str
    type: DimType
    density: Optional[str] = None  # dense | sparse (BSO / hybrid only)
    hierarchy_type: Optional[str] = None  # stored | dynamic | multiple (ASO only)
    order_weight: int = 50
    estimated_members: Optional[int] = None  # for sizing when members are placeholders
    members: list[Member] = Field(default_factory=list)
    attribute_of: Optional[str] = None
    notes: list[str] = Field(default_factory=list)
    requirement_ids: list[str] = Field(default_factory=list)
    decision_ids: list[str] = Field(default_factory=list)

    def leaves(self) -> list[Member]:
        parents = {m.parent for m in self.members}
        return [m for m in self.members if m.name not in parents and m.name != self.name]

    def stored_count(self) -> int:
        """Stored members (what drives BSO block size / block count)."""
        if self.estimated_members and any(m.placeholder for m in self.members):
            return self.estimated_members
        n = sum(1 for m in self.members if m.data_storage in ("store", "never share"))
        return max(n, 1)


class CalcIntent(BaseModel):
    id: str
    description: str
    cube: str
    trigger: str = "batch"  # on save | batch | admin
    artifact: str = "calc script"  # calc script | member formula | business rule | MDX
    requirement_ids: list[str] = Field(default_factory=list)


class Cube(BaseModel):
    name: str
    storage: Storage
    purpose: str = "input"  # input | reporting
    dimensions: list[str] = Field(default_factory=list)  # names in outline order
    decision_ids: list[str] = Field(default_factory=list)


class Integration(BaseModel):
    id: str
    source_system: str
    frequency: str = "monthly"
    grain: str = ""
    target_cube: str = ""
    method: str = ""
    drill_through: bool = False
    requirement_ids: list[str] = Field(default_factory=list)


class SecurityGroup(BaseModel):
    name: str
    role: str
    access: dict[str, str] = Field(default_factory=dict)  # dimension -> member/function + level
    description: str = ""


class Security(BaseModel):
    groups: list[SecurityGroup] = Field(default_factory=list)
    secured_dimensions: list[str] = Field(default_factory=list)
    approvals: dict[str, Any] = Field(default_factory=dict)


class Finding(BaseModel):
    level: str  # error | warning | info
    code: str
    message: str
    object: str = ""


class Settings(BaseModel):
    substitution_variables: dict[str, str] = Field(default_factory=dict)
    essbase: dict[str, Any] = Field(default_factory=dict)
    epbcs: dict[str, Any] = Field(default_factory=dict)
    sizing: dict[str, Any] = Field(default_factory=dict)


class Application(BaseModel):
    name: str = "PLANAPP"
    platform: Platform = Platform.epbcs
    app_type: str = ""  # EPBCS: custom | module ; Essbase: n/a
    modules: list[str] = Field(default_factory=list)
    multicurrency: bool = False
    currencies: list[str] = Field(default_factory=list)
    reporting_currency: str = "USD"
    fiscal_start_month: str = "Jan"
    start_year: int = 0
    current_year: int = 0
    end_year: int = 0


class Engagement(BaseModel):
    client_alias: str = "client"
    as_of: str = Field(default_factory=lambda: date.today().isoformat())
    sources: list[str] = Field(default_factory=list)
    llm: str = "heuristic"
    rule_pack_version: str = ""


class AppModel(BaseModel):
    engagement: Engagement = Field(default_factory=Engagement)
    sentences: list[Sentence] = Field(default_factory=list)
    requirements: list[Requirement] = Field(default_factory=list)
    facts: dict[str, Fact] = Field(default_factory=dict)
    questions: list[Question] = Field(default_factory=list)
    application: Application = Field(default_factory=Application)
    cubes: list[Cube] = Field(default_factory=list)
    dimensions: list[Dimension] = Field(default_factory=list)
    calc_intents: list[CalcIntent] = Field(default_factory=list)
    integrations: list[Integration] = Field(default_factory=list)
    security: Security = Field(default_factory=Security)
    settings: Settings = Field(default_factory=Settings)
    decisions: list[Decision] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)

    # ------------------------------------------------------------------ helpers
    def fact(self, key: str, default: Any = None) -> Any:
        f = self.facts.get(key)
        return default if f is None else f.value

    def dim(self, name: str) -> Optional[Dimension]:
        for d in self.dimensions:
            if d.name.lower() == name.lower():
                return d
        return None

    def dims_of(self, t: DimType) -> list[Dimension]:
        return [d for d in self.dimensions if d.type == t]

    def add_decision(self, statement: str, rule_id: str, *, rationale: str = "", source: str = "",
                     fact_keys: list[str] | None = None, requirement_ids: list[str] | None = None,
                     confidence: str | None = None) -> Decision:
        fact_keys = fact_keys or []
        reqs = set(requirement_ids or [])
        assumed = False
        for k in fact_keys:
            f = self.facts.get(k)
            if f is None:
                continue
            if f.source == FactSource.assumed:
                assumed = True
            reqs.update(self.requirement_ids_for_sentences(f.sentence_ids))
        d = Decision(
            id=f"D-{len(self.decisions) + 1:03d}", statement=statement, rule_id=rule_id,
            rationale=rationale, source=source, fact_keys=fact_keys,
            requirement_ids=sorted(reqs), confidence=confidence or ("low" if assumed else "high"),
        )
        self.decisions.append(d)
        return d

    def requirement_ids_for_sentences(self, sentence_ids: list[str]) -> list[str]:
        s = set(sentence_ids)
        return [r.id for r in self.requirements if s.intersection(r.source_sentence_ids)]

    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "error"]
