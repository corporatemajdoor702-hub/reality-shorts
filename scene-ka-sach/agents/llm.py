"""LLM gateway. Gemini (REST) in production; 'mock' replays JSON fixtures for offline tests.

Every call is budget-guarded and cost-recorded. Grounded calls (Google Search) return the
grounding source URLs so research claims can be traced to real pages.
"""
from __future__ import annotations
import json
import re
import time
from dataclasses import dataclass, field
from core import budget
from core.config import ROOT, env, settings
from core.http import request
from core.log import get

log = get("llm")
API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
FIXTURES = ROOT / "tests" / "fixtures"


class LLMError(RuntimeError):
    pass


class LLMRefused(LLMError):
    """The model declined this prompt (safety block). Retrying the same prompt wastes daily quota."""


@dataclass
class LLMResult:
    data: object
    text: str
    in_tokens: int = 0
    out_tokens: int = 0
    cost_inr: float = 0.0
    grounding: list[dict] = field(default_factory=list)  # [{uri,title}]


def _extract_json(text: str):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start < 0:
        raise LLMError("no JSON in model output")
    end = max(text.rfind("}"), text.rfind("]"))
    chunk = text[start:end + 1]
    try:
        return json.loads(chunk)
    except json.JSONDecodeError:
        # common model slips: raw newlines/tabs inside strings, trailing commas
        return json.loads(re.sub(r",\s*([}\]])", r"\1", chunk), strict=False)


def quota_detail(r) -> str:
    """Compact error text incl. which quota was hit (quotaId / quotaMetric / limit)."""
    try:
        e = r.json()["error"]
    except Exception:
        return r.text[:300]
    parts = [e.get("message", "")[:160]]
    for d in e.get("details", []):
        for v in d.get("violations", []) or []:
            parts.append(f"[{v.get('quotaId') or v.get('quotaMetric')} limit={v.get('quotaValue', '?')}]")
    return " ".join(parts)


def retry_delay(r) -> float | None:
    if r.status_code not in (429, 500, 503):
        return None
    try:
        for d in r.json()["error"].get("details", []):
            if "retryDelay" in d:
                return float(str(d["retryDelay"]).rstrip("s"))
    except Exception:
        pass
    return 5.0


def _resolve(uri: str) -> str:
    """Grounding URIs are redirect links; resolve to the publisher URL."""
    try:
        r = request("HEAD", uri, allow_redirects=True, retries=1, timeout=15)
        return r.url
    except Exception:
        return uri


def provider() -> str:
    p = env("SSK_LLM_PROVIDER") or settings()["providers"]["llm"]
    if p == "auto":
        return "claude" if env("ANTHROPIC_API_KEY") else "gemini"
    return p


def _claude(task: str, system: str, prompt: str, want_json: bool, ref: str) -> LLMResult:
    import anthropic
    c = settings()["claude"]
    eff = c["effort"].get(task, c["effort"]["default"])
    est_in = (len(system) + len(prompt)) // 3
    budget.guard("claude", budget.claude_cost(est_in, 8000))
    client = anthropic.Anthropic(max_retries=4, timeout=900)
    if want_json:
        system = system + "\n\nReply with ONLY the JSON object requested - no prose, no code fences."
    try:
        with client.beta.messages.stream(
            model=c["model"], max_tokens=c["max_tokens"], system=system,
            messages=[{"role": "user", "content": prompt}],
            thinking={"type": "adaptive"}, output_config={"effort": eff},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        ) as stream:
            msg = stream.get_final_message()
    except anthropic.RateLimitError as e:
        raise LLMError(f"{task}: Claude rate limit after retries: {e}") from e
    except anthropic.APIStatusError as e:
        raise LLMError(f"{task}: Claude HTTP {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise LLMError(f"{task}: Claude unreachable: {e}") from e
    tin, tout = msg.usage.input_tokens, msg.usage.output_tokens
    cost = budget.claude_cost(tin, tout)
    budget.record("claude", task, tin + tout, "tokens", cost, ref)
    if msg.stop_reason == "refusal":
        cat = getattr(msg.stop_details, "category", None) if msg.stop_details else None
        raise LLMRefused(f"{task}: Claude declined (category={cat})")
    if msg.stop_reason == "max_tokens":
        raise LLMError(f"{task}: Claude output hit max_tokens ({c['max_tokens']})")
    text = "".join(b.text for b in msg.content if b.type == "text")
    try:
        data = _extract_json(text) if want_json else text
    except (LLMError, json.JSONDecodeError) as e:
        raise LLMError(f"{task}: Claude returned unparsable JSON: {e}; tail={text[-160:]!r}") from e
    log.info("claude %s: %d in / %d out tokens, ₹%.2f", task, tin, tout, cost)
    return LLMResult(data, text, tin, tout, cost)


def complete(task: str, system: str, prompt: str, *, want_json: bool = True, grounded: bool = False,
             model: str | None = None, temperature: float | None = None, max_output_tokens: int = 65536,
             ref: str = "") -> LLMResult:
    prov = provider()
    if prov == "mock":
        return _mock(task)
    if prov == "claude" and not grounded:
        try:
            return _claude(task, system, prompt, want_json, ref)
        except LLMRefused:
            raise
        except (LLMError, budget.BudgetExceeded) as e:
            if not env("GEMINI_API_KEY"):
                raise
            log.warning("claude unavailable for %s (%s) — using Gemini", task, str(e)[:160])
    key = env("GEMINI_API_KEY")
    if not key:
        raise LLMError("GEMINI_API_KEY missing (set it in .env or use SSK_LLM_PROVIDER=mock for tests)")
    g = settings()["gemini"]
    model = model or (g["model_research"] if grounded else g["model_text"])
    est_in = (len(system) + len(prompt)) // 3
    budget.guard("gemini", budget.gemini_cost(est_in, max_output_tokens // 2, grounded))

    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature if temperature is not None else g["temperature"],
                             "maxOutputTokens": max_output_tokens},
    }
    if grounded:
        body["tools"] = [{"google_search": {}}]   # JSON mode can't combine with tools; we parse text
    elif want_json:
        body["generationConfig"]["responseMimeType"] = "application/json"

    last_err = None
    fallbacks = [m for m in g.get("fallback_models", []) if m != model] if not grounded and not env("SSK_NO_FALLBACK") else []
    for attempt in range(g["max_retries"] + 2 + len(fallbacks)):
        _pace()
        r = request("POST", API.format(model=model), params={"key": key}, json=body, timeout=300)
        if r.status_code != 200:
            last_err = f"HTTP {r.status_code}: {quota_detail(r)}"
            log.warning("gemini %s attempt %d failed: %s", task, attempt + 1, last_err)
            wait = retry_delay(r)
            if ("PerDay" in last_err or "limit=0" in last_err or r.status_code == 404) and fallbacks:
                model = fallbacks.pop(0)  # this model's daily allowance is used up: next model
                log.warning("gemini %s: switching to fallback model %s", task, model)
                continue
            if wait is None or wait > 90 or "PerDay" in last_err or "limit=0" in last_err:
                break  # daily quota / hard limit: retrying now cannot help
            time.sleep(max(wait, 20 if "PerMinute" in last_err else 0) + 1)
            continue
        j = r.json()
        um = j.get("usageMetadata", {})
        tin, tout = um.get("promptTokenCount", est_in), um.get("candidatesTokenCount", 0) + um.get("thoughtsTokenCount", 0)
        cost = budget.gemini_cost(tin, tout, grounded)
        budget.record("gemini", task, tin + tout, "tokens", cost, ref)
        if not j.get("candidates") and fallbacks:
            # prompt-level block (often a false positive on harmless text): another model may answer
            log.warning("gemini %s: %s blocked the prompt (%s) — trying %s", task, model,
                        j.get("promptFeedback", {}).get("blockReason"), fallbacks[0])
            model = fallbacks.pop(0)
            continue
        if not j.get("candidates"):
            fb = j.get("promptFeedback", {})
            raise LLMRefused(f"{task}: model returned no answer (blockReason={fb.get('blockReason')}, "
                             f"ratings={[x.get('category') for x in fb.get('safetyRatings', []) if x.get('blocked')]})")
        cand = j["candidates"][0]
        if cand.get("finishReason") in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "RECITATION", "SPII"):
            raise LLMRefused(f"{task}: answer withheld (finishReason={cand['finishReason']})")
        text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))
        gm = cand.get("groundingMetadata", {})
        grounding = [{"uri": _resolve(c["web"]["uri"]), "title": c["web"].get("title", "")}
                     for c in gm.get("groundingChunks", []) if "web" in c]
        try:
            data = _extract_json(text) if want_json else text
        except (LLMError, json.JSONDecodeError) as e:
            last_err = f"bad JSON: {e}"
            log.warning("gemini %s returned unparsable JSON (attempt %d): finish=%s out_tokens=%s len=%d err=%s tail=%r",
                        task, attempt + 1, cand.get("finishReason"), tout, len(text), str(e)[:120], text[-160:])
            if cand.get("finishReason") == "MAX_TOKENS":
                body["generationConfig"]["maxOutputTokens"] = 65536
            continue
        return LLMResult(data, text, tin, tout, cost, grounding)
    raise LLMError(f"{task} failed after retries: {last_err}")


_MOCK_CALLS: dict[str, int] = {}
_LAST_CALL = [0.0]


def _pace():
    """Free tier allows ~5 requests/min per model: keep calls >= SSK_GEMINI_MIN_GAP seconds apart."""
    gap = float(env("SSK_GEMINI_MIN_GAP") or settings()["gemini"].get("min_gap_seconds", 13))
    wait = _LAST_CALL[0] + gap - time.time()
    if wait > 0:
        time.sleep(wait)
    _LAST_CALL[0] = time.time()


def _mock(task: str) -> LLMResult:
    _MOCK_CALLS[task] = _MOCK_CALLS.get(task, 0) + 1
    variant = FIXTURES / f"mock_{task}.{_MOCK_CALLS[task]}.json"   # per-call variants, e.g. a 2nd distinct Short
    f = variant if variant.exists() else FIXTURES / f"mock_{task}.json"
    if not f.exists():
        raise LLMError(f"mock fixture missing: {f.name}")
    data = json.loads(f.read_text(encoding="utf-8"))
    grounding = data.pop("_grounding", []) if isinstance(data, dict) else []
    return LLMResult(data, json.dumps(data, ensure_ascii=False), grounding=grounding)
