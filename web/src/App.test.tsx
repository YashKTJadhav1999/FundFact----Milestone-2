import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import type { ChatResponse } from "./api";
import { detectPII, maskPII } from "./pii";
import { cardStyle, figureParts, sourceLabel } from "./presentation";
import { groupThreads } from "./threads";

const META = {
  welcome: "Hi! I answer factual questions about HDFC Mutual Fund schemes, using official sources.",
  subtitle: "Ask about expense ratios…",
  examples: [
    "What is the expense ratio of HDFC Mid Cap Fund?",
    "What is the lock-in period of HDFC ELSS Tax Saver Fund?",
    "How do I get my consolidated account statement?",
  ],
  disclaimer: "Facts-only. No investment advice.",
  pii_notice: "Please don't enter PAN, Aadhaar, account numbers, OTPs, email or phone numbers.",
  schemes: [
    { id: "hdfc-defence", name: "HDFC Defence Fund" },
    { id: "hdfc-mid-cap", name: "HDFC Mid Cap Fund" },
  ],
  last_updated: "2026-12-25",
};

function resp(over: Partial<ChatResponse>): ChatResponse {
  return {
    type: "answer",
    answer: "The expense ratio (TER) of HDFC Mid Cap Fund is 0.73% as on 22 Dec 2026.",
    citation: "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
    footer: "Last updated from sources: 25 Dec 2026",
    last_updated: "2026-12-25",
    scheme_id: "hdfc-mid-cap",
    thread_id: null,
    ...over,
  };
}

function json(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });
}

let chatReplies: (() => Response | Promise<Response>)[];
let chatBodies: { query: string; context_scheme_id?: string }[];

beforeEach(() => {
  localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
  chatReplies = [];
  chatBodies = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/meta")) return json(META);
      chatBodies.push(JSON.parse(String(init?.body)));
      const next = chatReplies.shift();
      if (!next) throw new Error("no reply queued");
      return next();
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

describe("welcome", () => {
  it("shows welcome text, 3 example chips, schemes and the disclaimer", async () => {
    render(<App />);
    expect(await screen.findByText(META.welcome)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /\?$/ })).toHaveLength(3);
    expect((await screen.findAllByText("HDFC Defence Fund")).length).toBeGreaterThanOrEqual(1);
    // disclaimer visible in header badge and footer
    expect(screen.getAllByText(/Facts-only\. No investment advice\./).length).toBeGreaterThanOrEqual(2);
  });

  it("an example chip sends the question and renders a compliant answer card", async () => {
    chatReplies.push(() => json(resp({})));
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: META.examples[0] }));
    const card = await screen.findByRole("article", { name: "Fact answer" });
    expect(within(card).getByText(/0\.73%/)).toBeInTheDocument();
    const links = within(card).getAllByRole("link");
    expect(links).toHaveLength(1);                                         // exactly one source link
    expect(links[0]).toHaveAttribute("target", "_blank");
    expect(links[0]).toHaveAttribute("rel", "noopener noreferrer");
    expect(links[0]).toHaveTextContent("groww.in · HDFC Mid Cap Fund");
    expect(within(card).getByText("Last updated from sources: 25 Dec 2026")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Conversation" })).getByText(META.examples[0])).toBeInTheDocument(); // user bubble
  });
});

describe("response types", () => {
  it("shows a refusal with its label, caution style and education link", async () => {
    chatReplies.push(() => json(resp({
      type: "refusal",
      answer: "I can only share factual information about mutual fund schemes, not investment advice or recommendations.",
      citation: "https://www.amfiindia.com/investor",
    })));
    render(<App />);
    await userEvent.type(await screen.findByLabelText("Your question"), "Should I invest in HDFC Mid Cap?{Enter}");
    const card = await screen.findByRole("article", { name: "Facts only answer" });
    expect(card).toHaveClass("card-caution");
    expect(within(card).getByRole("link")).toHaveTextContent("amfiindia.com · Investor education");
    expect(within(card).getByText(/Try asking about a fact instead/)).toBeInTheDocument();
  });

  it("clarify chips re-ask the question for the chosen scheme", async () => {
    chatReplies.push(() => json(resp({
      type: "clarify", scheme_id: null, citation: "https://www.hdfcfund.com/",
      answer: "Which HDFC Mutual Fund scheme do you mean? I can answer for: HDFC Defence Fund, HDFC Mid Cap Fund.",
    })));
    chatReplies.push(() => json(resp({ answer: "The minimum SIP amount for HDFC Defence Fund is ₹100.", scheme_id: "hdfc-defence" })));
    render(<App />);
    await userEvent.type(await screen.findByLabelText("Your question"), "What is the minimum SIP amount?{Enter}");
    const card = await screen.findByRole("article", { name: "Which scheme? answer" });
    await userEvent.click(within(card).getByRole("button", { name: "HDFC Defence Fund" }));
    await screen.findByText(/₹100/);
    expect(chatBodies[1].query).toBe("What is the minimum SIP amount? (HDFC Defence Fund)");
  });

  it("sends the previous scheme as context for follow-ups and New chat clears it", async () => {
    chatReplies.push(() => json(resp({})), () => json(resp({ answer: "HDFC Mid Cap Fund charges an exit load of 1%." })));
    render(<App />);
    const input = await screen.findByLabelText("Your question");
    await userEvent.type(input, "expense ratio of HDFC Mid Cap{Enter}");
    await screen.findByText(/0\.73%/);
    await userEvent.type(input, "and its exit load?{Enter}");
    await waitFor(() => expect(screen.getAllByRole("article", { name: "Fact answer" })).toHaveLength(2));
    expect(screen.getAllByRole("article", { name: "Fact answer" })[1]).toHaveTextContent("exit load of 1%");
    expect(chatBodies[0].context_scheme_id).toBeUndefined();
    expect(chatBodies[1].context_scheme_id).toBe("hdfc-mid-cap");
    await userEvent.click(screen.getByRole("button", { name: "New thread" }));
    expect(await screen.findByText(META.welcome)).toBeInTheDocument();
  });

  it.each([
    ["performance_redirect", "https://www.hdfcfund.com/our-products/hdfc-multi-cap-fund", "Performance answer"],
    ["performance_redirect", "https://www.amfiindia.com/net-asset-value", "NAV answer"],
    ["not_found", "https://www.hdfcfund.com/", "Not in my sources answer"],
    ["pii_blocked", "https://investor.sebi.gov.in/", "Privacy answer"],
    ["unavailable", "https://www.hdfcfund.com/", "Temporarily unavailable answer"],
  ] as const)("renders %s (%s) with a label", async (type, citation, name) => {
    chatReplies.push(() => json(resp({ type, citation, answer: "Some text." }), type === "unavailable" ? 503 : 200));
    render(<App />);
    await userEvent.type(await screen.findByLabelText("Your question"), "a question{Enter}");
    const card = await screen.findByRole("article", { name });
    expect(within(card).getAllByRole("link")).toHaveLength(1);
  });
});

describe("input states", () => {
  it("warns about PII before sending and disables send", async () => {
    render(<App />);
    await userEvent.type(await screen.findByLabelText("Your question"), "My PAN is ABCDE1234F");
    expect(screen.getByRole("alert")).toHaveTextContent("This looks like personal information (PAN)");
    expect(screen.getByRole("button", { name: "Send question" })).toBeDisabled();
    expect(chatBodies).toHaveLength(0);
  });

  it("counts characters and blocks over 500", async () => {
    render(<App />);
    const input = await screen.findByLabelText("Your question");
    await userEvent.click(input);
    await userEvent.paste("x".repeat(501));
    expect(screen.getByText("501 / 500")).toHaveClass("over");
    expect(screen.getByText("Please keep questions under 500 characters.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send question" })).toBeDisabled();
  });

  it("shows a loading card while waiting", async () => {
    let release!: (r: Response) => void;
    chatReplies.push(() => new Promise<Response>((r) => { release = r; }));
    render(<App />);
    await userEvent.type(await screen.findByLabelText("Your question"), "expense ratio of HDFC Mid Cap{Enter}");
    expect(await screen.findByText("Checking official sources…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send question" })).toBeDisabled();
    release(json(resp({})));
    await screen.findByText(/0\.73%/);
    expect(screen.queryByText("Checking official sources…")).not.toBeInTheDocument();
  });
});

describe("errors", () => {
  it("rate limit shows a toast", async () => {
    chatReplies.push(() => json({ error: "rate_limited", message: "slow down" }, 429, { "Retry-After": "5" }));
    render(<App />);
    await userEvent.type(await screen.findByLabelText("Your question"), "expense ratio of HDFC Mid Cap{Enter}");
    expect(await screen.findByRole("status")).toHaveTextContent("You're asking quickly!");
  });

  it("network error shows a retry card that resends the question", async () => {
    chatReplies.push(() => Promise.reject(new TypeError("Failed to fetch")), () => json(resp({})));
    render(<App />);
    await userEvent.type(await screen.findByLabelText("Your question"), "expense ratio of HDFC Mid Cap{Enter}");
    expect(await screen.findByText(/Couldn't reach the server/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Retry/ }));
    await screen.findByText(/0\.73%/);
    expect(chatBodies).toHaveLength(2);
    const convo = screen.getByRole("region", { name: "Conversation" });
    expect(within(convo).getAllByText("expense ratio of HDFC Mid Cap")).toHaveLength(1);   // no duplicate bubble
  });

  it("keeps working with fallback text if /api/meta fails", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("down"); }));
    render(<App />);
    expect(await screen.findByText(META.welcome)).toBeInTheDocument();
  });
});

describe("threads", () => {
  async function askOne(q: string) {
    chatReplies.push(() => json(resp({})));
    await userEvent.type(await screen.findByLabelText("Your question"), `${q}{Enter}`);
    await screen.findAllByRole("article", { name: "Fact answer" });
  }

  it("lists asked questions in the sidebar, survives reload, and switches threads", async () => {
    const { unmount } = render(<App />);
    const history = () => screen.getByRole("navigation", { name: "Chat history" });
    expect(await screen.findByText("Your questions will appear here.")).toBeInTheDocument();

    await askOne("expense ratio of HDFC Mid Cap");
    expect(within(history()).getByRole("button", { name: /^expense ratio of HDFC Mid Cap/ })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("expense ratio of HDFC Mid Cap");

    await userEvent.click(screen.getByRole("button", { name: "New thread" }));
    expect(await screen.findByText(META.welcome)).toBeInTheDocument();
    await askOne("TER of HDFC Defence");
    expect(within(history()).getAllByRole("button", { name: /^(?!Delete)/ })).toHaveLength(2);

    unmount();                                   // reload: history comes back from localStorage
    render(<App />);
    await userEvent.click(within(history()).getByRole("button", { name: /^expense ratio of HDFC Mid Cap/ }));
    const convo = screen.getByRole("region", { name: "Conversation" });
    expect(within(convo).getByText("expense ratio of HDFC Mid Cap")).toBeInTheDocument();
    expect(within(convo).getByRole("article", { name: "Fact answer" })).toHaveTextContent("0.73%");
  });

  it("uses each thread's own scheme as follow-up context", async () => {
    render(<App />);
    await askOne("expense ratio of HDFC Mid Cap");
    await userEvent.click(screen.getByRole("button", { name: "New thread" }));
    chatReplies.push(() => json(resp({})));
    await userEvent.type(await screen.findByLabelText("Your question"), "and its exit load?{Enter}");
    await screen.findByRole("article", { name: "Fact answer" });
    expect(chatBodies[1].context_scheme_id).toBeUndefined();        // new thread starts without context
  });

  it("deletes a thread after confirmation", async () => {
    render(<App />);
    await askOne("expense ratio of HDFC Mid Cap");
    const history = screen.getByRole("navigation", { name: "Chat history" });
    await userEvent.click(within(history).getByRole("button", { name: /Delete thread: expense ratio/ }));
    await userEvent.click(within(history).getByRole("button", { name: "Cancel" }));
    expect(within(history).getByRole("button", { name: /^expense ratio of HDFC Mid Cap/ })).toBeInTheDocument();

    await userEvent.click(within(history).getByRole("button", { name: /Delete thread: expense ratio/ }));
    await userEvent.click(within(history).getByRole("button", { name: "Delete" }));
    expect(within(history).queryByRole("button", { name: /^expense ratio of HDFC Mid Cap/ })).not.toBeInTheDocument();
    expect(await screen.findByText(META.welcome)).toBeInTheDocument();   // deleting the open thread resets the view
    expect(JSON.parse(localStorage.getItem("fundfacts.threads.v1") ?? "[]")).toHaveLength(0);
  });

  it("never stores the text of a PII-blocked question", async () => {
    chatReplies.push(() => json(resp({ type: "pii_blocked", citation: "https://investor.sebi.gov.in/", answer: "Please don't share personal details." })));
    render(<App />);
    // the server can block text the client-side helper lets through
    await userEvent.type(await screen.findByLabelText("Your question"), "what is my folio balance{Enter}");
    await screen.findByRole("article", { name: "Privacy answer" });
    const stored = JSON.parse(localStorage.getItem("fundfacts.threads.v1") ?? "[]");
    expect(stored[0].messages[1].query).toBe("");
  });
});

describe("theme", () => {
  it("toggles Day/Night, sets data-theme and remembers the choice", async () => {
    render(<App />);
    const toggle = await screen.findByRole("button", { name: /Switch to night mode/ });
    expect(document.documentElement.dataset.theme).toBe("light");
    await userEvent.click(toggle);
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("fundfacts.theme")).toBe("dark");
    expect(screen.getByRole("button", { name: /Switch to day mode/ })).toBeInTheDocument();
  });
});

describe("helpers", () => {
  it("detects the same PII as the server and ignores look-alikes", () => {
    expect(detectPII("pan abcde1234f")).toEqual(["PAN"]);
    expect(detectPII("call 9876543210")).toEqual(["phone number"]);
    expect(detectPII("mail a.b@c.com")).toEqual(["email address"]);
    expect(detectPII("aadhaar 2345 6789 0123")).toContain("Aadhaar");
    expect(detectPII("my OTP is 482913")).toContain("OTP");
    for (const ok of ["Scheme code 118989", "ISIN INF179K01XQ0", "SIP ₹5000", "0.73% as on 22 Dec 2026", "HDFC Top 100"]) {
      expect(detectPII(ok)).toEqual([]);
    }
  });

  it("masks PII in the user's own bubble", () => {
    expect(maskPII("My PAN is ABCPE1234F")).toBe("My PAN is •••••1234F");
  });

  it("emphasises key figures without changing the text", () => {
    const parts = figureParts("TER is 0.73% and the minimum SIP is ₹1,000 with a lock-in of 3 years.");
    expect(parts.filter((p) => p.figure).map((p) => p.text)).toEqual(["0.73%", "₹1,000", "3 years"]);
    expect(parts.map((p) => p.text).join("")).toBe("TER is 0.73% and the minimum SIP is ₹1,000 with a lock-in of 3 years.");
  });

  it("groups threads by day", () => {
    const now = new Date(2026, 11, 26, 12).getTime();
    const t = (id: string, ago: number) => ({ id, title: id, createdAt: 0, updatedAt: now - ago, contextScheme: null, messages: [] });
    const groups = groupThreads([t("a", 1000), t("b", 86_400_000), t("c", 3 * 86_400_000), t("d", 30 * 86_400_000)], now);
    expect(groups.map((g) => [g.label, g.threads.map((x) => x.id)])).toEqual([
      ["Today", ["a"]], ["Yesterday", ["b"]], ["Previous 7 days", ["c"]], ["Older", ["d"]],
    ]);
  });

  it("maps response types to labels and source chips", () => {
    expect(cardStyle(resp({ citation: "https://mfs.kfintech.com/x" })).label).toBe("How to");
    expect(sourceLabel(resp({ citation: "https://mfs.kfintech.com/investor/x", scheme_id: null }), [])).toBe(
      "mfs.kfintech.com · Consolidated Account Statement",
    );
    expect(sourceLabel(resp({ type: "clarify", citation: "https://www.hdfcfund.com/", scheme_id: null }), [])).toBe("hdfcfund.com");
  });
});
