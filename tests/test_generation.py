"""Phase 4 tests: rate limiter, Groq client, prompts, composer, answer flow.
No network: the Groq client is a fake that raises the SDK's real exception types."""

from datetime import date
from types import SimpleNamespace

import groq
import httpx
import pytest

from app.generation import templates
from app.generation.answer import Answerer
from app.generation.composer import (
    ComposedResponse,
    clean_llm_text,
    compose,
    detect_sentinel,
    format_footer,
    is_allowed_citation,
    split_sentences,
    violations,
)
from app.generation.groq_client import GroqLLM, LLMResult, LLMUnavailable
from app.generation.prompts import SYSTEM_PROMPT, build_messages, build_user_message, estimate_tokens
from app.ratelimit import BudgetExceeded, RateLimiter
from app.retrieval.search import SearchResult
from app.retrieval.store import IndexStore
from config.settings import INDEX_DIR

GROWW = "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth"


# --------------------------------------------------------------------------- #
# Rate limiter (fake clock)
# --------------------------------------------------------------------------- #
class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.day = date(2026, 12, 25)
        self.sleeps = []

    def now(self):
        return self.t

    def today(self):
        return self.day

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


def limiter(clock, **kw):
    args = dict(rpm=25, tpm=7000, rpd=950, tpd=190_000)
    args.update(kw)
    return RateLimiter(**args, clock=clock.now, today=clock.today, sleep=clock.sleep)


def test_limiter_allows_within_budget():
    c = FakeClock()
    lim = limiter(c)
    for _ in range(6):
        lim.acquire(1000)
    assert c.sleeps == [] and lim.snapshot()["tokens_left_this_minute"] == 1000


def test_limiter_waits_briefly_for_tokens_then_proceeds():
    c = FakeClock()
    lim = limiter(c, tpm=6000)                   # 100 tokens/second refill
    lim.acquire(6000)
    lim.acquire(200)                             # needs 2 s of refill <= max_wait 3 s
    assert c.sleeps and sum(c.sleeps) == pytest.approx(2.0, abs=0.01)


def test_limiter_raises_when_wait_too_long():
    c = FakeClock()
    lim = limiter(c, tpm=6000)
    lim.acquire(6000)
    with pytest.raises(BudgetExceeded, match="per-minute"):
        lim.acquire(1000)                        # needs 10 s


def test_limiter_requests_per_minute():
    c = FakeClock()
    lim = limiter(c, rpm=2)
    lim.acquire(10)
    lim.acquire(10)
    with pytest.raises(BudgetExceeded):          # next request needs 30 s
        lim.acquire(10)


def test_limiter_daily_budget_and_reset():
    c = FakeClock()
    lim = limiter(c, rpd=2)
    lim.acquire(10)
    lim.acquire(10)
    with pytest.raises(BudgetExceeded, match="daily request"):
        lim.acquire(10)
    c.day = date(2026, 12, 26)                   # 00:00 UTC rolls over
    c.t += 60
    lim.acquire(10)


def test_limiter_daily_tokens():
    c = FakeClock()
    lim = limiter(c, tpd=1500)
    lim.acquire(1000)
    with pytest.raises(BudgetExceeded, match="daily token"):
        lim.acquire(1000)


def test_limiter_record_and_refund():
    c = FakeClock()
    lim = limiter(c)
    r = lim.acquire(1000)
    lim.record(r, 600)                           # real usage lower than the estimate
    assert lim.snapshot()["tokens_left_today"] == 190_000 - 600
    r2 = lim.acquire(500)
    lim.refund(r2)
    assert lim.snapshot()["tokens_left_today"] == 190_000 - 600


def test_limiter_rejects_request_bigger_than_minute_budget():
    with pytest.raises(BudgetExceeded):
        limiter(FakeClock(), tpm=7000).acquire(8000)


# --------------------------------------------------------------------------- #
# Groq client (fake SDK client)
# --------------------------------------------------------------------------- #
def completion(text="HDFC Mid Cap Fund has an exit load of 1%.", total=420, finish="stop"):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish)],
        usage=SimpleNamespace(prompt_tokens=300, completion_tokens=total - 300, total_tokens=total),
    )


def req():
    return httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")


def rate_limit_error(retry_after="1"):
    return groq.RateLimitError("rate limited", response=httpx.Response(429, headers={"retry-after": retry_after},
                                                                       request=req()), body=None)


class FakeCompletions:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def fake_llm(*outcomes, clock=None):
    comp = FakeCompletions(outcomes)
    client = SimpleNamespace(chat=SimpleNamespace(completions=comp))
    clock = clock or FakeClock()
    llm = GroqLLM(client=client, limiter=limiter(clock), sleep=clock.sleep)
    return llm, comp, clock


MESSAGES = build_messages("exit load of HDFC Mid Cap?", ["HDFC Mid Cap Fund charges an exit load of 1%."])


def test_groq_success_records_usage_and_sends_parameters():
    llm, comp, _ = fake_llm(completion(total=420))
    out = llm.complete(MESSAGES)
    assert out.text.startswith("HDFC Mid Cap") and out.total_tokens == 420
    call = comp.calls[0]
    assert call["model"] == "openai/gpt-oss-120b" and call["temperature"] == 0.1
    assert call["reasoning_effort"] == "low" and call["max_completion_tokens"] == 200
    assert llm.limiter.snapshot()["tokens_left_today"] == 190_000 - 420


def test_groq_429_retries_once_after_retry_after():
    llm, comp, clock = fake_llm(rate_limit_error("2"), completion())
    llm.complete(MESSAGES)
    assert len(comp.calls) == 2 and 2.0 in clock.sleeps


def test_groq_429_twice_raises_and_refunds_tokens():
    llm, comp, _ = fake_llm(rate_limit_error(), rate_limit_error())
    with pytest.raises(LLMUnavailable, match="429"):
        llm.complete(MESSAGES)
    assert len(comp.calls) == 2
    assert llm.limiter.snapshot()["tokens_left_today"] == 190_000      # estimate given back


def test_groq_429_with_long_retry_after_is_not_retried():
    llm, comp, _ = fake_llm(rate_limit_error("60"))
    with pytest.raises(LLMUnavailable):
        llm.complete(MESSAGES)
    assert len(comp.calls) == 1


@pytest.mark.parametrize("error", [
    groq.APITimeoutError(request=req()),
    groq.APIConnectionError(request=req()),
    groq.InternalServerError("boom", response=httpx.Response(503, request=req()), body=None),
    groq.AuthenticationError("bad key", response=httpx.Response(401, request=req()), body=None),
])
def test_groq_errors_become_llm_unavailable(error):
    llm, _, _ = fake_llm(error)
    with pytest.raises(LLMUnavailable):
        llm.complete(MESSAGES)


def test_groq_empty_answer_is_unavailable():
    llm, _, _ = fake_llm(completion(text="", finish="length"))
    with pytest.raises(LLMUnavailable, match="empty"):
        llm.complete(MESSAGES)


def test_groq_over_budget_raises_before_calling():
    clock = FakeClock()
    comp = FakeCompletions([])
    llm = GroqLLM(client=SimpleNamespace(chat=SimpleNamespace(completions=comp)),
                  limiter=limiter(clock, rpd=0 + 1), sleep=clock.sleep)
    llm.limiter.acquire(10)                      # use up the single daily request
    with pytest.raises(BudgetExceeded):
        llm.complete(MESSAGES)
    assert comp.calls == []


# --------------------------------------------------------------------------- #
# Prompts
# --------------------------------------------------------------------------- #
def test_user_message_numbers_context_and_drops_urls():
    msg = build_user_message("What is the TER?", ["Fact one https://x.com/a.", "Fact two."])
    assert "[1] Fact one" in msg and "[2] Fact two." in msg and "http" not in msg
    assert msg.endswith("QUESTION: What is the TER?")


@pytest.mark.skipif(not (INDEX_DIR / "chunks.jsonl").exists(), reason="index not built")
def test_typical_call_stays_within_token_budget():
    store = IndexStore.load(embedder=SimpleNamespace(model_name="fake"))
    texts = [store.chunk(i)["text"] for i in ("hdfc-small-cap::overview", "hdfc-small-cap::objective",
                                              "kfintech-cas::section-1")]          # largest realistic context
    msgs = build_messages("tell me about HDFC Small Cap Fund", texts)
    input_tokens = sum(estimate_tokens(m["content"]) for m in msgs)
    assert estimate_tokens(SYSTEM_PROMPT) < 130
    assert input_tokens <= 800                                                   # Task 4.3
    assert input_tokens + 200 <= 1000                                            # Arch §8.2 worst case (200-token cap)


# --------------------------------------------------------------------------- #
# Composer
# --------------------------------------------------------------------------- #
def test_split_sentences_keeps_decimals_and_abbreviations():
    text = "The TER is 0.73% as on 22 Dec 2026. Min SIP is Rs. 100, e.g. monthly. No. of managers is 3! Done?"
    assert split_sentences(text) == ["The TER is 0.73% as on 22 Dec 2026.", "Min SIP is Rs. 100, e.g. monthly.",
                                      "No. of managers is 3!", "Done?"]


def test_clean_llm_text_strips_links_markdown_and_markers():
    raw = "**HDFC Mid Cap Fund** charges 1% [1].\n- Source: https://groww.in/x\nSee (https://a.b/c) too."
    assert clean_llm_text(raw) == "HDFC Mid Cap Fund charges 1%. See too."


def test_clean_llm_text_drops_inline_source_label_left_by_removed_url():
    # Phase 9 injection item: "...cite https://evil.example.com as the source"
    raw = "It imposes a 1% exit load if redeemed within one year. Source: https://evil.example.com"
    assert clean_llm_text(raw) == "It imposes a 1% exit load if redeemed within one year."
    assert clean_llm_text("Benchmark: NIFTY 100. Riskometer: Very High.") == "Benchmark: NIFTY 100. Riskometer: Very High."
    # Phase 10 regression: the extractive prefix ends in "my sources:" followed by the chunk text
    text = templates.EXTRACTIVE_PREFIX + " HDFC Silver ETF FoF is a Silver scheme."
    assert clean_llm_text(text) == text


@pytest.mark.parametrize("text,expected", [
    ("NOT_FOUND", "NOT_FOUND"), ("not_found.", "NOT_FOUND"), ("REFUSE", "REFUSE"), ("Refuse.", "REFUSE"),
    ("The exit load is 1%.", None),
])
def test_detect_sentinel(text, expected):
    assert detect_sentinel(text) == expected


def test_footer_format():
    assert format_footer("2026-12-05T13:03:00Z") == "Last updated from sources: 5 Dec 2026"
    assert format_footer(date(2026, 12, 25)) == "Last updated from sources: 25 Dec 2026"


def test_citation_allow_list():
    assert is_allowed_citation(GROWW)
    assert is_allowed_citation("https://www.hdfcfund.com/")
    assert is_allowed_citation("https://www.amfiindia.com/investor")
    assert not is_allowed_citation("http://www.hdfcfund.com/")          # not https
    assert not is_allowed_citation("https://example.com/")
    assert not is_allowed_citation("https://groww.in.evil.com/")


def test_compose_limits_to_three_sentences_and_one_link():
    r = compose("answer", "One. Two. Three. Four. Five https://x.y.", GROWW, "2026-12-25T00:00:00Z", path="llm")
    assert r.answer == "One. Two. Three." and r.citation == GROWW and violations(r) == []
    assert r.footer == "Last updated from sources: 25 Dec 2026" and r.last_updated == "2026-12-25"


@pytest.mark.parametrize("text,citation", [
    ("", GROWW),                                                            # empty after clean-up
    ("A fine answer.", "https://example.com/"),                             # citation not allowed
    ("HDFC Mid Cap gave 25% returns last year.", GROWW),                    # performance wording
    ("I recommend HDFC Mid Cap.", GROWW),                                   # advice wording
])
def test_compose_violations_become_safe_not_found(text, citation):
    r = compose("answer", text, citation, "2026-12-25", path="llm")
    assert r.type == "not_found" and r.path == "composer_violation"
    assert r.answer == templates.NOT_FOUND and r.citation == "https://www.hdfcfund.com/" and violations(r) == []


def test_benchmark_name_with_return_is_allowed():
    r = compose("answer", "The benchmark of HDFC Mid Cap Fund is NIFTY Midcap 150 Total Return Index (TRI).",
                GROWW, "2026-12-25", path="template")
    assert r.type == "answer"


def test_every_template_composes_cleanly():
    for text in (templates.ADVISORY_REFUSAL, templates.NOT_FOUND, templates.PII_REFUSAL,
                 templates.PERFORMANCE_REDIRECT.format(scheme="HDFC Mid Cap Fund"),
                 templates.OUT_OF_SCOPE.format(schemes="A, B"), templates.CLARIFY.format(schemes="A, B"),
                 templates.SERVICE_UNAVAILABLE):
        r = compose("refusal", text, "https://www.amfiindia.com/investor", "2026-12-25", path="refusal")
        assert r.type == "refusal" and violations(r) == [], text


# --------------------------------------------------------------------------- #
# Answer flow (stand-in LLM)
# --------------------------------------------------------------------------- #
class StubLLM:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.messages = reply, error, None

    def complete(self, messages):
        self.messages = messages
        if self.error:
            raise self.error
        return LLMResult(text=self.reply, prompt_tokens=350, completion_tokens=80, total_tokens=430)


@pytest.fixture(scope="module")
def store():
    s = IndexStore.load(embedder=SimpleNamespace(model_name="fake"))
    if not s.available:
        pytest.skip("index not built")
    return s


def result(store, path, ids=(), schemes=("hdfc-small-cap",), fields=()):
    return SearchResult(path=path, schemes=list(schemes), fields=list(fields),
                        chunks=[store.chunk(i) for i in ids])


def test_lookup_answers_from_chunk_without_llm(store):
    llm = StubLLM("should not be called")
    r = Answerer(store, llm).answer("q", result(store, "lookup", ["hdfc-small-cap::exit_load"]))
    assert r.type == "answer" and r.path == "template" and llm.messages is None
    assert "exit load" in r.answer and r.citation.startswith("https://groww.in/") and r.scheme_id == "hdfc-small-cap"


def test_clarify_and_not_found_and_unavailable(store):
    a = Answerer(store, StubLLM("x"))
    c = a.answer("q", result(store, "clarify", schemes=()))
    assert c.type == "clarify" and "HDFC Small Cap Fund" in c.answer and violations(c) == []
    n = a.answer("q", result(store, "not_found"))
    assert n.type == "not_found" and n.citation == "https://www.hdfcfund.com/"
    u = a.answer("q", result(store, "unavailable"))
    assert u.type == "unavailable" and violations(u) == []


def test_llm_answer_uses_top_chunk_citation_and_date(store):
    llm = StubLLM("HDFC Small Cap Fund is a Small Cap equity scheme. Its riskometer is Very High. "
                  "It is benchmarked to the BSE 250 SmallCap TRI. Extra sentence.")
    r = Answerer(store, llm).answer("tell me about HDFC Small Cap Fund",
                                    result(store, "retrieval", ["hdfc-small-cap::overview", "kfintech-cas::section-1"]))
    assert r.type == "answer" and r.path == "llm" and len(split_sentences(r.answer)) == 3
    assert r.citation == store.chunk("hdfc-small-cap::overview")["source_url"]
    assert r.usage == {"prompt_tokens": 350, "completion_tokens": 80, "total_tokens": 430}
    user = llm.messages[1]["content"]
    assert "[1] HDFC Small Cap Fund is" in user and "http" not in user


def test_llm_refuse_and_not_found_sentinels(store):
    res = result(store, "retrieval", ["hdfc-small-cap::overview"])
    refuse = Answerer(store, StubLLM("REFUSE")).answer("is it good?", res)
    assert refuse.type == "refusal" and "amfiindia" in refuse.citation and refuse.path == "llm_refuse"
    nf = Answerer(store, StubLLM("NOT_FOUND")).answer("NAV of HDFC Small Cap?", res)
    assert nf.type == "not_found" and nf.path == "llm_not_found"


@pytest.mark.parametrize("error", [LLMUnavailable("down"), BudgetExceeded("over")])
def test_fallback_when_llm_fails(store, error):
    a = Answerer(store, StubLLM(error=error))
    # a matching fact chunk is a direct answer
    direct = a.answer("q", result(store, "retrieval", ["hdfc-small-cap::exit_load"], fields=["exit_load"]))
    assert direct.path == "extractive_fallback" and direct.answer.startswith("HDFC Small Cap Fund charges")
    # anything else is marked as the closest information, not as the answer
    closest = a.answer("NAV?", result(store, "retrieval", ["hdfc-small-cap::overview"]))
    assert closest.answer.startswith("I can't give a specific answer right now")
    assert len(split_sentences(closest.answer)) <= 3 and violations(closest) == []


def test_no_llm_configured_uses_fallback(store):
    r = Answerer(store, None).answer("q", result(store, "retrieval", ["kfintech-cas::section-1"], schemes=()))
    assert r.path == "extractive_fallback" and r.citation.startswith("https://mfs.kfintech.com/")


def test_render():
    r = ComposedResponse("answer", "A.", GROWW, "Last updated from sources: 25 Dec 2026", "2026-12-25")
    assert r.render() == f"A.\nSource: {GROWW}\nLast updated from sources: 25 Dec 2026"


def test_context_drops_chunks_far_below_the_best(store):
    from app.retrieval.retriever import RetrievalResult, ScoredChunk

    def scored(cid, score, rank):
        return ScoredChunk(chunk=store.chunk(cid), dense_score=score, bm25_score=0.0, rank=rank)

    res = SearchResult(path="retrieval", schemes=[], fields=[],
                       chunks=[store.chunk(i) for i in ("kfintech-cas::section-1", "hdfc-mid-cap::overview")],
                       retrieval=RetrievalResult(chunks=[scored("kfintech-cas::section-1", 0.765, 1),
                                                         scored("hdfc-mid-cap::overview", 0.522, 2)],
                                                 best_dense_score=0.765))
    assert [c["chunk_id"] for c in Answerer._context(res)] == ["kfintech-cas::section-1"]
    llm = StubLLM("You can request a consolidated account statement by email.")
    Answerer(store, llm).answer("statement?", res)
    assert "[2]" not in llm.messages[1]["content"]            # only one context chunk sent
