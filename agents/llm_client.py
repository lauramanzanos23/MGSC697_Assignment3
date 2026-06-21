"""
LLM client — OpenAI GPT-4o-mini wrapper for the Healthcare Triage MAS.

Loads OPENAI_API_KEY from a .env file in the project root (if present).
All agent LLM calls go through llm_call(), which:
  1. Hits GPT-4o-mini with JSON-mode enabled.
  2. Logs token usage to stdout.
  3. Falls back to the caller-supplied `fallback` dict on any error
     (missing key, network failure, rate limit, malformed JSON).

This means the simulation degrades gracefully to rule-based logic
rather than crashing when the API is unavailable.
"""

from __future__ import annotations
import json
import os
import time
from pathlib import Path

# ── Load .env from project root ────────────────────────────────────────────────
def _load_env() -> None:
    env_file = Path(__file__).parent.parent / ".env"
    if env_file.exists():
        with open(env_file) as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                # Remove surrounding quotes if present
                value = value.strip().strip('"').strip("'")
                os.environ.setdefault(key.strip(), value)

_load_env()

# ── Initialise OpenAI client ───────────────────────────────────────────────────
try:
    from openai import OpenAI
    _api_key = os.environ.get("OPENAI_API_KEY", "")
    _client: OpenAI | None = OpenAI(api_key=_api_key) if _api_key else None
    LLM_AVAILABLE = bool(_api_key)
except ImportError:
    _client = None
    LLM_AVAILABLE = False

MODEL = "gpt-4o-mini"

# ── Token usage tracker ────────────────────────────────────────────────────────
_token_log: list[dict] = []

def get_token_usage() -> dict:
    """Return aggregate token usage across all LLM calls this session."""
    if not _token_log:
        return {"total_calls": 0, "total_tokens": 0, "total_cost_usd": 0.0}
    total = sum(t["tokens"] for t in _token_log)
    # GPT-4o-mini pricing: ~$0.15/1M input + $0.60/1M output ≈ $0.40/1M blended
    cost = round(total * 0.40 / 1_000_000, 6)
    return {
        "total_calls": len(_token_log),
        "total_tokens": total,
        "total_cost_usd": cost,
        "calls": _token_log,
    }


# ── Core call function ─────────────────────────────────────────────────────────
def llm_call(
    agent_id: str,
    system_prompt: str,
    user_content: str,
    fallback: dict,
) -> dict:
    """
    Make a GPT-4o-mini JSON-mode call.

    Parameters
    ----------
    agent_id : str
        Name of the calling agent (for logging).
    system_prompt : str
        Clinical role and output schema definition.
    user_content : str
        JSON-serialised patient data.
    fallback : dict
        Return value if the API call fails for any reason.

    Returns
    -------
    dict
        Parsed JSON from GPT-4o-mini, or `fallback` on error.
    """
    if not LLM_AVAILABLE or _client is None:
        print(f"  [LLM:{agent_id}] OPENAI_API_KEY not set — using rule-based fallback")
        return fallback

    t0 = time.time()
    try:
        response = _client.chat.completions.create(
            model=MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            response_format={"type": "json_object"},
            temperature=0.1,   # low temp for consistent clinical reasoning
            max_tokens=700,
        )
        latency_ms = round((time.time() - t0) * 1000)
        tokens = response.usage.total_tokens if response.usage else 0

        _token_log.append({
            "agent": agent_id,
            "tokens": tokens,
            "latency_ms": latency_ms,
        })

        result = json.loads(response.choices[0].message.content)
        print(f"  [LLM:{agent_id}] {MODEL} — {tokens} tokens, {latency_ms} ms")
        return result

    except json.JSONDecodeError as e:
        print(f"  [LLM:{agent_id}] JSON parse error: {e} — using fallback")
        return fallback
    except Exception as e:
        print(f"  [LLM:{agent_id}] API error: {e} — using fallback")
        return fallback
