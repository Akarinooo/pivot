"""Optional Claude summary. Claude only sees the facts we collected, and is told not to add any."""
import threading

from core.config import ANTHROPIC_API_KEY, CLAUDE_FAST_MODEL, CLAUDE_MODEL

_client = None
_client_lock = threading.Lock()

SYSTEM = (
    "You are a portfolio analyst assistant. Write a short, plain-English brief using ONLY the facts provided. "
    "Do not add outside information, price targets or predictions that are not in the facts. "
    "Cite the date and source for every news or analyst claim. If the facts are thin or mixed, say so. "
    "End with one line: 'Not financial advice.'"
)


def available():
    return bool(ANTHROPIC_API_KEY)


def _get_client():
    global _client
    with _client_lock:
        if _client is None:
            import anthropic  # lazy import: saves >1s on app startup
            _client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        return _client


def _create(**kwargs):
    client = _get_client()
    if kwargs.get("model") in ("claude-sonnet-5-5", "claude-opus-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2"):
        # re-run on a fallback model if a safety classifier declines
        return client.beta.messages.create(**kwargs, betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    return client.messages.create(**kwargs)


TONE_SCHEMA = {
    "type": "object",
    "properties": {"labels": {"type": "array", "items": {"type": "string", "enum": ["positive", "negative", "neutral"]}}},
    "required": ["labels"], "additionalProperties": False,
}


def classify_headlines(ticker, titles):
    """One label per headline: is this news good, bad or neutral for the stock's price?"""
    import json
    numbered = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(titles))
    resp = _create(
        model=CLAUDE_FAST_MODEL, max_tokens=1500, output_config={"effort": "low", "format": {"type": "json_schema", "schema": TONE_SCHEMA}},
        messages=[{"role": "user", "content": f"For each headline, is it positive, negative or neutral news for {ticker}'s share price? "
                                              f"Headlines about other companies or general market chatter are neutral. "
                                              f"Return exactly {len(titles)} labels in order.\n\n{numbered}"}])
    if resp.stop_reason == "refusal":
        return None
    labels = json.loads("".join(b.text for b in resp.content if b.type == "text"))["labels"]
    return labels if len(labels) == len(titles) else None


def summarize(ticker, facts_text):
    resp = _create(model=CLAUDE_MODEL, max_tokens=2000, system=SYSTEM,
                   output_config={"effort": "low"},
                   messages=[{"role": "user", "content": f"Holding: {ticker}\n\nFacts:\n{facts_text}\n\n"
                              "In at most 6 bullet points: why this holding is flagged, what supports or "
                              "contradicts that, and what upcoming event matters most."}])
    if resp.stop_reason == "refusal":
        return "The AI summary was declined for this request.", 0, 0
    text = "".join(b.text for b in resp.content if b.type == "text")
    u = resp.usage
    return text, u.input_tokens, u.output_tokens
