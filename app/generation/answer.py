"""Search result -> compliant response (Task 4.5).

    lookup      -> the fact chunk's own sentence (no LLM)
    clarify     -> "which scheme?" template
    not_found   -> not-found template
    unavailable -> service-unavailable template (index missing / model mismatch)
    retrieval   -> LLM over the top chunks; REFUSE / NOT_FOUND sentinels honoured.
                   If the LLM is over budget or unreachable: extractive fallback,
                   i.e. the top chunk's own text, still with citation and footer.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from app.generation import templates
from app.generation.composer import (
    SENTINEL_NOT_FOUND,
    SENTINEL_REFUSE,
    ComposedResponse,
    amc_home,
    compose,
    detect_sentinel,
    education_link,
    limit_sentences,
)
from app.generation.groq_client import LLMUnavailable
from app.generation.prompts import build_messages
from app.ratelimit import BudgetExceeded
from app.retrieval.search import SearchResult
from app.retrieval.store import IndexStore
from pipeline.chunk import display_name

log = logging.getLogger("app.generation.answer")

# Context chunks must score within this much of the best chunk's dense score.
CONTEXT_SCORE_MARGIN = 0.15


@dataclass
class Answerer:
    store: IndexStore
    llm: object | None = None          # GroqLLM or a stand-in with .complete(messages); None = no LLM

    # ------------------------------------------------------------------ helpers
    @property
    def index_date(self) -> str:
        return self.store.manifest.get("run_date") or "1970-01-01"

    def scheme_list(self) -> str:
        names = sorted({display_name(c["scheme_name"]) for c in self.store.chunks if c.get("scheme_name")})
        return ", ".join(names)

    def _template(self, type: str, text: str, citation: str, path: str, scheme_id: str | None = None):
        return compose(type, text, citation, self.index_date, scheme_id=scheme_id, path=path)

    def _from_chunk(self, chunk: dict, path: str, scheme_id: str | None, usage: dict | None = None):
        return compose("answer", chunk["text"], chunk["source_url"], chunk["fetched_at"],
                       scheme_id=scheme_id, path=path, usage=usage, fallback_as_of=self.index_date)

    # ------------------------------------------------------------------ main
    def answer(self, query: str, result: SearchResult) -> ComposedResponse:
        scheme_id = result.schemes[0] if len(result.schemes) == 1 else None

        if result.path == "lookup":
            return self._from_chunk(result.chunks[0], "template", scheme_id)
        if result.path == "clarify":
            return self._template("clarify", templates.CLARIFY.format(schemes=self.scheme_list()),
                                  amc_home(), "clarify")
        if result.path == "unavailable":
            return compose("unavailable", templates.SERVICE_UNAVAILABLE, amc_home(),
                           self.index_date, path="degraded")
        if result.path == "not_found" or not result.chunks:
            return self._template("not_found", templates.NOT_FOUND, amc_home(), "not_found", scheme_id)
        return self._generate(query, result, scheme_id)

    def _generate(self, query: str, result: SearchResult, scheme_id: str | None) -> ComposedResponse:
        top = result.chunks[0]
        if self.llm is None:
            return self._extractive(top, result, scheme_id, "no LLM configured")
        try:
            out = self.llm.complete(build_messages(query, [c["text"] for c in self._context(result)]))
        except (BudgetExceeded, LLMUnavailable) as e:
            return self._extractive(top, result, scheme_id, str(e))

        usage = {"prompt_tokens": out.prompt_tokens, "completion_tokens": out.completion_tokens,
                 "total_tokens": out.total_tokens}
        sentinel = detect_sentinel(out.text)
        if sentinel == SENTINEL_REFUSE:
            return compose("refusal", templates.ADVISORY_REFUSAL, education_link("amfi"), self.index_date,
                           scheme_id=scheme_id, path="llm_refuse", usage=usage)
        if sentinel == SENTINEL_NOT_FOUND:
            return compose("not_found", templates.NOT_FOUND, amc_home(), self.index_date,
                           scheme_id=scheme_id, path="llm_not_found", usage=usage)
        return compose("answer", out.text, top["source_url"], top["fetched_at"], scheme_id=scheme_id,
                       path="llm", usage=usage, fallback_as_of=self.index_date)

    @staticmethod
    def _context(result: SearchResult) -> list[dict]:
        """Chunks sent to the LLM: drop those scoring far below the best one.

        Shared chunks (e.g. the ~170-token KFintech statement text) pass every scheme
        filter and would otherwise fill the 3rd slot of unrelated questions, almost
        doubling the prompt (Phase 5 measurement: 569 vs 320 prompt tokens).
        """
        scored = result.retrieval.chunks if result.retrieval else []
        if not scored:
            return result.chunks
        best = max(c.dense_score for c in scored)
        kept = [c.chunk for c in scored if c.dense_score >= best - CONTEXT_SCORE_MARGIN]
        return kept or result.chunks[:1]

    def _extractive(self, chunk: dict, result: SearchResult, scheme_id: str | None,
                    reason: str) -> ComposedResponse:
        """Answer from the top chunk without the LLM.

        Only a fact chunk of the field the user asked about is a direct answer.
        Otherwise (e.g. "NAV of HDFC Mid Cap" retrieving the overview) we cannot
        tell whether the chunk answers the question, so say it is the closest
        information rather than presenting it as the answer.
        """
        log.warning("LLM fallback to extractive answer: %s", reason)
        direct = len(result.fields) == 1 and chunk.get("field") == result.fields[0]
        if direct:
            text = limit_sentences(chunk["text"])
        else:
            text = templates.EXTRACTIVE_PREFIX + " " + limit_sentences(chunk["text"], 2)
        return compose("answer", text, chunk["source_url"], chunk["fetched_at"], scheme_id=scheme_id,
                       path="extractive_fallback", fallback_as_of=self.index_date)
