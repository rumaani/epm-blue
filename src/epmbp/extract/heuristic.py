"""Stage 2 (offline): deterministic keyword/pattern extraction.

Works with no LLM at all, so the tool runs on a locked-down client laptop. The LLM
extractor (llm.py) produces the same structure and is merged on top of this.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..model import Fact, FactSource, Requirement, Sentence

MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
CURRENCIES = ["USD", "GBP", "EUR", "INR", "CAD", "AUD", "JPY", "CNY", "CHF", "MXN", "BRL", "SGD",
              "HKD", "ZAR", "SEK", "NOK", "DKK", "NZD", "PLN", "AED"]
CURRENCY_WORDS = {"dollar": "USD", "us dollars": "USD", "pound": "GBP", "sterling": "GBP", "euro": "EUR",
                  "rupee": "INR", "yen": "JPY", "canadian dollar": "CAD", "australian dollar": "AUD"}

CATEGORY_PATTERNS: dict[str, list[str]] = {
    "dimensionality": [r"\bby (?:cost cent|department|product|entity|region|customer|channel|project|market|"
                       r"legal entit|business unit|location|employee|country|brand|sku|fund|site)",
                       r"\bdimension", r"\bgranular", r"\bhierarch", r"\broll(?:s)? ?up", r"\blevel of detail",
                       r"\bcost cent(?:er|re)s?\b", r"\bproduct lines?\b", r"\bfiscal", r"\bcurrenc"],
    "platform": [r"\be?pbcs\b", r"\bessbase\b", r"\bplanning cloud\b", r"\bepm cloud\b", r"\bon[- ]prem"],
    "calculation": [r"\bforecast", r"\ballocat", r"\bdriver", r"\bcalculat", r"\brolling", r"\bconver(?:t|sion)",
                    r"\baggregat", r"\bformula", r"\bspread", r"\bseed", r"\bgrowth rate", r"\bwhat[- ]if",
                    r"\btranslat", r"\bdepreciat"],
    "reporting": [r"\breport", r"\bdashboard", r"\bsmart ?view", r"\bad[- ]hoc", r"\banaly[sz]", r"\bdrill",
                  r"\bvariance", r"\bkpi"],
    "input_workflow": [r"\benter", r"\binput", r"\bsubmit", r"\bapprov", r"\breview", r"\bsign[- ]off",
                       r"\bworkflow", r"\btask list", r"\bforms?\b", r"\bpromot"],
    "integration": [r"\bload", r"\bintegrat", r"\bfeed", r"\bsource(?:d)? from", r"\binterface", r"\bextract",
                    r"\bnightly", r"\bERP\b", r"\bEBS\b", r"\bSAP\b", r"\bWorkday\b", r"\bNetSuite\b",
                    r"\bFusion\b", r"\bSnowflake\b", r"\bdata warehouse", r"\bGL\b", r"\bgeneral ledger"],
    "security": [r"\baccess", r"\brestrict", r"\bonly see", r"\bsecurity", r"\broles?\b", r"\bpermission",
                 r"\bconfidential", r"\bshould not see", r"\bcannot see"],
    "performance": [r"\bperformance", r"\bseconds?\b", r"\bminutes?\b", r"\bresponse time", r"\bconcurrent",
                    r"\b\d[\d,]* (?:users|planners)", r"\bfast"],
    "audit": [r"\baudit", r"\bSOX\b", r"\bcomplian", r"\bchange history", r"\btrack changes"],
    "metadata": [r"\bmetadata", r"\bEDM(?:CS)?\b", r"\bmaster data", r"\bhierarchy maintenance",
                 r"\bdata management"],
}

# canonical dimension -> (patterns, dimension type)
DIM_SYNONYMS: dict[str, tuple[list[str], str]] = {
    "Entity": ([r"cost cent(?:er|re)s?", r"departments?", r"legal entit(?:y|ies)", r"business units?",
                r"entit(?:y|ies)", r"compan(?:y|ies)", r"subsidiar(?:y|ies)"], "entity"),
    "Product": ([r"products?", r"product lines?", r"skus?", r"brands?", r"product famil(?:y|ies)"], "generic"),
    "Customer": ([r"customers?", r"customer segments?"], "generic"),
    "Channel": ([r"channels?", r"sales channels?"], "generic"),
    "Project": ([r"projects?"], "generic"),
    "Employee": ([r"employees?", r"positions?", r"jobs?"], "generic"),
    "Market": ([r"markets?"], "generic"),
    "Location": ([r"locations?", r"sites?", r"plants?", r"stores\b"], "generic"),
    "Fund": ([r"funds?", r"grants?"], "generic"),
}
ENTITY_LEVEL_WORDS = {"region": "Region", "regions": "Region", "country": "Country", "countries": "Country",
                      "division": "Division", "divisions": "Division", "segment": "Segment",
                      "segments": "Segment", "geography": "Geography", "geographies": "Geography"}

SOURCE_SYSTEMS = {
    r"\bOracle EBS\b|\bE-Business Suite\b|\bEBS\b": "Oracle EBS",
    r"\bFusion\b|\bOracle ERP Cloud\b|\bERP Cloud\b": "Oracle Fusion ERP Cloud",
    r"\bSAP\b|\bS/4\s?HANA\b": "SAP",
    r"\bWorkday\b": "Workday",
    r"\bNetSuite\b": "NetSuite",
    r"\bPeopleSoft\b": "PeopleSoft",
    r"\bSnowflake\b": "Snowflake",
    r"\bSQL Server\b": "SQL Server",
    r"\bdata warehouse\b|\bEDW\b": "Data warehouse",
    r"\bflat files?\b|\bcsv\b|\bspreadsheets?\b|\bexcel\b": "Flat file",
    r"\bSalesforce\b": "Salesforce",
    r"\bADP\b": "ADP",
}


@dataclass
class Extraction:
    requirements: list[Requirement] = field(default_factory=list)
    facts: dict[str, Fact] = field(default_factory=dict)
    context_sentence_ids: list[str] = field(default_factory=list)

    def set(self, key: str, value: Any, sid: str | None = None, note: str = "") -> None:
        f = self.facts.get(key)
        if f is None:
            self.facts[key] = Fact(key=key, value=value, source=FactSource.extracted,
                                   sentence_ids=[sid] if sid else [], note=note)
            return
        if isinstance(f.value, list) and isinstance(value, list):
            for v in value:
                if v not in f.value:
                    f.value.append(v)
        else:
            f.value = value
        if sid and sid not in f.sentence_ids:
            f.sentence_ids.append(sid)


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def _scaled(n: str, unit: str | None) -> int:
    v = _num(n)
    u = (unit or "").lower()
    if u in ("k", "thousand"):
        v *= 1_000
    elif u in ("m", "mm", "million"):
        v *= 1_000_000
    elif u in ("b", "bn", "billion"):
        v *= 1_000_000_000
    return int(v)


def _count_near(text: str, noun_pattern: str) -> int | None:
    m = re.search(r"(?:about|around|approximately|approx\.?|~|roughly|over|nearly|up to)?\s*"
                  r"(\d[\d,]*(?:\.\d+)?)\s*(k|thousand|m|mm|million|bn|billion)?\+?\s*(?:\w+\s){0,2}?(?:" + noun_pattern + r")\b",
                  text, re.I)
    if m:
        return _scaled(m.group(1), m.group(2))
    return None


def classify(text: str) -> list[str]:
    cats = []
    for cat, pats in CATEGORY_PATTERNS.items():
        if any(re.search(p, text, re.I) for p in pats):
            cats.append(cat)
    return cats


def extract(sentences: list[Sentence]) -> Extraction:
    ex = Extraction()
    rn = 1
    for s in sentences:
        cats = classify(s.text)
        if cats:
            ex.requirements.append(Requirement(id=f"R-{rn:03d}", text=s.text, categories=cats,
                                               source_sentence_ids=[s.id],
                                               priority="must" if re.search(r"\b(must|required|need|needs|shall)\b",
                                                                            s.text, re.I) else "should"))
            rn += 1
        else:
            ex.context_sentence_ids.append(s.id)
        _facts_from_sentence(ex, s)
    _derive(ex)
    return ex


def _facts_from_sentence(ex: Extraction, s: Sentence) -> None:
    t = s.text
    tl = t.lower()
    sid = s.id

    # ---- platform
    if re.search(r"\b(e?pbcs|planning and budgeting|epm cloud planning|oracle planning|planning cloud|"
                 r"hyperion planning|freeform|enterprise planning)\b", tl):
        ex.set("platform", "epbcs", sid)
    elif re.search(r"\bessbase\b", tl):
        ex.set("platform", "essbase", sid)
    if re.search(r"\b(oci|oracle cloud|marketplace)\b", tl):
        ex.set("hosting", "cloud", sid)
    if re.search(r"\b(on[- ]prem(?:ise)?|11\.1\.2)", tl):
        ex.set("hosting", "on-premises", sid)
    m = re.search(r"\b(21c|26ai|19c)\b", tl)
    if m:
        ex.set("essbase_version", m.group(1), sid)

    # ---- modules / purpose
    mods = []
    if re.search(r"p&l|income statement|balance sheet|cash ?flow|revenue planning|expense planning|"
                 r"opex|financial statements?|financials\b", tl):
        mods.append("financials")
    if re.search(r"(?:headcount|fte) (?:planning|plan|forecast)|salar(?:y|ies)|compensation|workforce|"
                 r"employee benefits|merit", tl):
        mods.append("workforce")
    if re.search(r"capex|capital (?:expenditure|planning|projects?)|fixed assets?|depreciation", tl):
        mods.append("capital")
    if re.search(r"project (?:planning|costs?|revenue)|projects?\b.*\bbudget", tl):
        mods.append("projects")
    out_of_scope = bool(re.search(r"out of scope|not in scope|separate (?:\w+ )?(?:tool|system|application)|"
                                  r"excluded|not part of", tl))
    if mods and not out_of_scope:
        ex.set("epbcs_modules", mods, sid)

    planning = bool(re.search(r"\b(budget|forecast|plan|planning|what[- ]if|scenario model|"
                              r"enter|input|submit|projection)", tl))
    negated = bool(re.search(r"\b(no|not|without|never|out of scope)\b[^.;]*\b(budget|forecast|plan|input|enter)", tl))
    if negated:
        planning = False
    reporting = bool(re.search(r"\b(report|reporting|dashboard|ad[- ]hoc|analy[sz]|kpi)", tl))
    if planning:
        ex.set("_planning_signal", True, sid)
    if reporting:
        ex.set("_reporting_signal", True, sid)
    if re.search(r"\b(enter|input|submit|key in|write[- ]back|what[- ]if|adjust)", tl) and not negated:
        ex.set("write_back", True, sid)
    if re.search(r"\bread[- ]only\b|\bno (?:data )?input\b|\breporting only\b", tl):
        ex.set("write_back", False, sid)

    # ---- forecast horizon / rolling
    if "rolling" in tl:
        ex.set("rolling_forecast", True, sid)
    m = re.search(r"(\d{1,2})[- ]?(?:month|mo)\b", tl)
    if m and re.search(r"forecast|rolling|horizon|outlook", tl):
        ex.set("forecast_horizon_months", int(m.group(1)), sid)
    m = re.search(r"(\d{1,2})[- ]?(?:year|yr)s? (?:of )?(?:history|actuals|historical)", tl) or \
        re.search(r"(?:history|actuals) (?:for|of) (?:the )?(?:last |past )?(\d{1,2}) years?", tl)
    if m:
        ex.set("history_years", int(m.group(1)), sid)
    m = re.search(r"(\d{1,2})[- ]?(?:year|yr)s? (?:of )?(?:plan|planning|strategic|long[- ]range|out[- ]years?)", tl)
    if m:
        ex.set("plan_years", int(m.group(1)), sid)

    # ---- calendar
    m = re.search(r"fiscal (?:year|yr) (?:starts?|begins?|runs?) (?:in |on |from )?(\w+)", tl) or \
        re.search(r"(\w+)[- ](?:to|through|-)[- ]\w+ fiscal (?:year|calendar)", tl) or \
        re.search(r"(\w+) fiscal year", tl)
    if m and m.group(1)[:3] in MONTHS:
        ex.set("fiscal_start_month", m.group(1)[:3].title(), sid)
    if re.search(r"calendar year|jan(?:uary)?[- ](?:to|through|-)[- ]dec", tl):
        ex.set("fiscal_start_month", "Jan", sid)
    if re.search(r"\bweekly\b|\bby week\b|\b4-4-5\b|\b445\b|\b4-5-4\b", tl) and \
            re.search(r"plan|forecast|report|granular|period|week", tl):
        ex.set("period_granularity", "weekly", sid)
    if re.search(r"\bdaily (?:plan|forecast|sales|granularity)", tl):
        ex.set("period_granularity", "daily", sid)

    # ---- currency
    found = [c for c in CURRENCIES if re.search(r"\b" + c + r"\b", t)]
    for word, code in CURRENCY_WORDS.items():
        if re.search(r"\b" + word + r"s?\b", tl) and code not in found:
            found.append(code)
    if found:
        ex.set("currencies", found, sid)
    if re.search(r"multi[- ]?currency|currency conversion|currency translation|local currency|fx rates?|"
                 r"exchange rates?", tl):
        ex.set("multicurrency", True, sid)
    m = re.search(r"report(?:ing|ed)? (?:currency )?(?:is |in |of )?([A-Z]{3})\b", t) or \
        re.search(r"\b([A-Z]{3}) (?:as the )?reporting currency", t)
    if m and m.group(1) in CURRENCIES:
        ex.set("reporting_currency", m.group(1), sid)

    # ---- dimensions and counts
    for dim, (pats, _dtype) in DIM_SYNONYMS.items():
        for p in pats:
            mm = re.search(r"\b" + p + r"\b", tl)
            if not mm:
                continue
            if dim == "Project" and re.search(r"implementation project|this project|the project", tl):
                continue
            if dim == "Employee" and re.search(r"\bjobs? (?:run|runs|schedul)|batch jobs?", tl):
                continue
            ex.set("custom_dimensions", [dim], sid, note=f"from '{mm.group(0)}'")
            cnt = _count_near(t, p)
            if cnt and cnt > 1:
                ex.set(f"count_{dim.lower()}", cnt, sid)
            break
    for word, level in ENTITY_LEVEL_WORDS.items():
        if re.search(r"\b" + word + r"\b", tl):
            ex.set("entity_levels", [level], sid)
    cnt = _count_near(t, r"accounts?|gl accounts?|line items?")
    if cnt and cnt > 1 and re.search(r"account|line item", tl):
        ex.set("count_account", cnt, sid)
    cnt = _count_near(t, r"users?|planners?|budget holders?|people")
    if cnt and cnt > 1:
        ex.set("user_count", cnt, sid)
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(k|thousand|m|mm|million|b|bn|billion)?\s*(?:rows|records|"
                  r"transactions|lines|data points|cells)", tl)
    if m:
        ex.set("data_volume_rows", _scaled(m.group(1), m.group(2)), sid)

    # ---- scenarios
    sc = []
    for word, name in [("actual", "Actual"), ("budget", "Budget"), ("forecast", "Forecast"),
                       ("plan", "Plan"), ("outlook", "Outlook"), ("long range", "LRP"),
                       ("strategic plan", "LRP")]:
        if re.search(r"\b" + word + r"s?\b", tl):
            sc.append(name)
    if sc:
        ex.set("scenarios", sc, sid)

    # ---- workflow / approvals
    if re.search(r"approv|sign[- ]off|promot(?:e|ion)|review and submit|submit for review", tl):
        ex.set("approvals", True, sid)
        m = re.search(r"(?:approv\w*|sign[- ]off|review\w*) (?:by|at) (?:the )?(\w+(?: \w+)?)", tl)
        if m:
            ex.set("approval_by", m.group(1), sid)

    # ---- calculations
    if re.search(r"allocat", tl):
        ex.set("allocations", True, sid)
    if re.search(r"driver[- ]based|drivers?\b", tl):
        ex.set("driver_based", True, sid)
    if re.search(r"intercompany|eliminat", tl):
        ex.set("intercompany", True, sid)
    if re.search(r"\bspread", tl):
        ex.set("spreading", True, sid)
    if re.search(r"\b(prior year|last year|seed|copy actuals|trend)", tl):
        ex.set("seeding", True, sid)

    # ---- integration
    srcs = [name for pat, name in SOURCE_SYSTEMS.items() if re.search(pat, t, re.I)]
    if srcs and re.search(r"load|integrat|feed|source|from|extract|interface|actuals|pull", tl):
        ex.set("actuals_sources", srcs, sid)
    m = re.search(r"\b(nightly|daily|weekly|monthly|hourly|real[- ]time)\b", tl)
    if m and re.search(r"load|refresh|feed|integrat|sync|update", tl):
        ex.set("load_frequency", m.group(1).replace("nightly", "daily"), sid)
    if re.search(r"drill[- ]?(?:through|back|down to (?:the )?(?:source|transaction|gl|ledger|journal))", tl):
        ex.set("drill_through", True, sid)
    if re.search(r"\bEDM(?:CS)?\b|enterprise data management", t, re.I):
        ex.set("metadata_source", "EDMCS", sid)

    # ---- security / audit
    if re.search(r"only see|restrict|should not see|cannot see|access (?:to|by|is limited)|secur", tl):
        m = re.search(r"(?:their own|own|by|to their|assigned) (cost cent\w+|departments?|regions?|entit\w+|"
                      r"business units?|products?|countr\w+)", tl)
        ex.set("security_by", m.group(1) if m else "entity", sid)
    if re.search(r"\bsox\b|sarbanes|audit trail|change history|track changes|audit", tl):
        ex.set("sox", True, sid)

    # ---- performance
    m = re.search(r"(?:within|under|less than|in) (\d+) (seconds|minutes)", tl)
    if m:
        ex.set("performance_target", f"{m.group(1)} {m.group(2)}", sid)
    if re.search(r"\bad[- ]hoc\b|slice and dice|smart ?view analysis", tl):
        ex.set("adhoc_analysis", True, sid)


def _derive(ex: Extraction) -> None:
    p = ex.facts.pop("_planning_signal", None)
    r = ex.facts.pop("_reporting_signal", None)
    if p or r:
        purpose = "both" if (p and r) else ("planning" if p else "reporting")
        sids = sorted(set((p.sentence_ids if p else []) + (r.sentence_ids if r else [])))
        ex.facts["purpose"] = Fact(key="purpose", value=purpose, source=FactSource.derived, sentence_ids=sids)
    cur = ex.facts.get("currencies")
    if cur and len(cur.value) > 1 and "multicurrency" not in ex.facts:
        ex.facts["multicurrency"] = Fact(key="multicurrency", value=True, source=FactSource.derived,
                                         sentence_ids=cur.sentence_ids, note="more than one currency named")
    dims = ex.facts.get("custom_dimensions")
    if dims and "Location" in dims.value and "Entity" not in dims.value:
        # plants / sites / locations are the planning entities when nothing else is named
        dims.value = ["Entity" if d == "Location" else d for d in dims.value]
        dims.note = "locations/plants/sites used as Entity"
        loc = ex.facts.pop("count_location", None)
        if loc and "count_entity" not in ex.facts:
            ex.facts["count_entity"] = Fact(key="count_entity", value=loc.value, source=FactSource.extracted,
                                            sentence_ids=loc.sentence_ids)
    sc = ex.facts.get("scenarios")
    if sc and "Budget" in sc.value and "Plan" in sc.value:
        sc.value.remove("Plan")
    if "approval_by" in ex.facts:
        v = ex.facts["approval_by"].value
        lvl = ENTITY_LEVEL_WORDS.get(v.split()[0]) if v else None
        if lvl:
            ex.set("entity_levels", [lvl])
