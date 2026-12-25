"""Pre-retrieval gate (Task 5.3): PII guard + intent classifier -> fixed responses.

    gate = Gate(store)
    decision = gate.evaluate(query)
    if decision.response:          # blocked / refused / redirected: no retrieval, no LLM
        return decision.response
    # else: factual -> Searcher (Phase 3) -> Answerer (Phase 4)

Every response goes through the composer, so it has exactly one allow-listed
link and the footer. PII queries are never logged raw (only the PII types).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from functools import lru_cache

from app.generation import templates
from app.generation.composer import ComposedResponse, amc_home, compose, education_link, reference_links
from app.guardrails.intent import Intent, classify
from app.guardrails.pii import PIIType, detect
from app.retrieval.resolver import SchemeResolver
from app.retrieval.store import IndexStore
from config.settings import DATA_DIR
from pipeline.chunk import display_name

log = logging.getLogger("app.guardrails.gate")


@dataclass
class GateDecision:
    response: ComposedResponse | None
    intent: Intent | None = None
    pii: list[PIIType] = field(default_factory=list)
    schemes: list[str] = field(default_factory=list)


@lru_cache
def official_scheme_link(scheme_id: str) -> str | None:
    """The scheme's own page on hdfcfund.com, if the processed record has one."""
    path = DATA_DIR / "processed" / f"{scheme_id}.json"
    if not path.exists():
        return None
    links = json.loads(path.read_text(encoding="utf-8")).get("official_links") or {}
    return links.get("scheme_page") or links.get("sid") or links.get("brochure")


class Gate:
    def __init__(self, store: IndexStore, resolver: SchemeResolver | None = None) -> None:
        self.store = store
        self.resolver = resolver or SchemeResolver()

    @property
    def as_of(self) -> str:
        return self.store.manifest.get("run_date") or "1970-01-01"

    def _scheme_names(self) -> dict[str, str]:
        return {c["scheme_id"]: display_name(c["scheme_name"]) for c in self.store.chunks if c.get("scheme_name")}

    def _respond(self, type: str, text: str, citation: str, path: str, scheme_id: str | None = None):
        return compose(type, text, citation, self.as_of, scheme_id=scheme_id, path=path)

    def evaluate(self, query: str) -> GateDecision:
        pii = detect(query)
        if pii:
            log.info("pii_blocked types=%s", [t.value for t in pii])      # never the query itself
            return GateDecision(self._respond("pii_blocked", templates.PII_REFUSAL, education_link("sebi"),
                                              "pii_blocked"), pii=pii)

        schemes = self.resolver.resolve(query)
        intent = classify(query, schemes)
        if intent.kind == "factual":
            return GateDecision(None, intent, schemes=schemes)

        scheme_id = schemes[0] if len(schemes) == 1 else None
        names = self._scheme_names()
        scheme_name = names.get(scheme_id, "HDFC Mutual Fund schemes") if scheme_id else "HDFC Mutual Fund schemes"

        if intent.kind == "unavailable":
            r = self._respond("not_found", intent.topic.message, intent.topic.citation, "unavailable_topic", scheme_id)
        elif intent.kind == "advisory":
            r = self._respond("refusal", templates.ADVISORY_REFUSAL, education_link("amfi"), "refusal", scheme_id)
        elif intent.kind == "performance":
            link = (official_scheme_link(scheme_id) if scheme_id else None) or amc_home()
            r = self._respond("performance_redirect", templates.PERFORMANCE_REDIRECT.format(scheme=scheme_name),
                              link, "performance_redirect", scheme_id)
        elif intent.kind == "nav":
            r = self._respond("performance_redirect", templates.NAV_REDIRECT.format(scheme=scheme_name),
                              reference_links()["nav"], "nav_redirect", scheme_id)
        else:   # out_of_scope
            r = self._respond("out_of_scope",
                              templates.OUT_OF_SCOPE.format(schemes=", ".join(sorted(names.values()))),
                              amc_home(), "out_of_scope", scheme_id)
        return GateDecision(r, intent, schemes=schemes)
