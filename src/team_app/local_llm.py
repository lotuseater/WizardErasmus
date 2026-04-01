"""
Local LLM wrapper for Wizard Erasmus Team Orchestrator.
Uses Ollama REST API (http://localhost:11434) with graceful fallback.

Two models:
- qwen2.5-coder:3b — code summarization, generation (2-4s)
- llama3.2:1b — fast classification (200ms)

Every function returns a dict with "fallback": bool.
When True, the caller should use raw text instead.
"""

import json
import os
import sys
import time
from urllib.request import urlopen, Request
from urllib.error import URLError

# ── Config: reads config/default.yaml → local_llm section ───────────
_config_cache = None


def _read_config() -> dict:
    """Read local_llm section from config/default.yaml. Cached after first read."""
    global _config_cache
    if _config_cache is not None:
        return _config_cache
    _config_cache = {}
    try:
        config_paths = [
            os.path.join(os.path.dirname(__file__), "..", "..", "config", "default.yaml"),
            os.path.join(os.getcwd(), "config", "default.yaml"),
        ]
        for path in config_paths:
            path = os.path.normpath(path)
            if not os.path.exists(path):
                continue
            in_section = False
            with open(path) as f:
                for line in f:
                    if line.startswith("local_llm:"):
                        in_section = True
                        continue
                    if in_section:
                        if line[0:1] not in (" ", "\t", ""):
                            break
                        key_val = line.strip().split(":", 1)
                        if len(key_val) == 2:
                            k = key_val[0].strip()
                            v = key_val[1].strip().strip('"').strip("'")
                            if v == "true":
                                v = True
                            elif v == "false":
                                v = False
                            _config_cache[k] = v
            if _config_cache:
                break
    except Exception:
        pass
    return _config_cache


def _cfg(env_key: str, config_key: str, default: str) -> str:
    """Resolve setting: env var > config/default.yaml > hardcoded default."""
    val = os.environ.get(env_key)
    if val:
        return val
    cfg_val = _read_config().get(config_key, "")
    return cfg_val if cfg_val else default


def _is_enabled() -> bool:
    """Check if local LLM usage is enabled.
    Checks: env WIZARD_LOCAL_LLM_ENABLED=1 > config local_llm.enabled > False."""
    env_val = os.environ.get("WIZARD_LOCAL_LLM_ENABLED")
    if env_val is not None:
        return env_val == "1"
    return _read_config().get("enabled", False) is True


OLLAMA_URL = _cfg("OLLAMA_URL", "url", "http://localhost:11434")
DEFAULT_MODEL = _cfg("WIZARD_LLM_MODEL", "model", "qwen2.5-coder:3b")
FAST_MODEL = _cfg("WIZARD_LLM_FAST_MODEL", "fast_model", DEFAULT_MODEL)

# Cache availability to avoid repeated 3s timeout probes
_ollama_available = None
_ollama_checked_at = 0


def check_ollama_available() -> dict:
    """Probe Ollama server. Returns available models and latency."""
    try:
        t0 = time.time()
        resp = urlopen(f"{OLLAMA_URL}/api/tags", timeout=8)
        data = json.loads(resp.read())
        models = [m["name"] for m in data.get("models", [])]
        return {
            "available": True,
            "models": models,
            "latency_ms": int((time.time() - t0) * 1000),
        }
    except (URLError, OSError, json.JSONDecodeError):
        return {"available": False, "models": [], "latency_ms": -1}


def ensure_model(model_name: str = DEFAULT_MODEL) -> dict:
    """Check if model is available. Returns status."""
    status = check_ollama_available()
    if not status["available"]:
        return {"ready": False, "model": model_name, "error": "Ollama not running"}
    if any(model_name in m for m in status["models"]):
        return {"ready": True, "model": model_name}
    return {"ready": False, "model": model_name, "error": f"Model {model_name} not pulled"}


def _is_ollama_up() -> bool:
    """Fast cached check — re-probes every 30s. Respects enabled flag."""
    if not _is_enabled():
        return False
    global _ollama_available, _ollama_checked_at
    now = time.time()
    if _ollama_available is not None and (now - _ollama_checked_at) < 30:
        return _ollama_available
    status = check_ollama_available()
    _ollama_available = status["available"]
    _ollama_checked_at = now
    return _ollama_available



# ── Self-assessment: decide when local LLM should handle a task ───
# Calibrated from benchmark results (test_local_llm_quality.py):
#   Classification: 100% accuracy, 4.6s avg → ALWAYS use local
#   Error classification: 88% accuracy, 5.0s → use local
#   Summarization: 100% adequate, 15.9s → use local ONLY if time budget allows
#   Commit messages: usable, 10.6s → use local
#   Architecture/design/debug → NEVER use local (0% tested, too complex)

# Tier 1: Always use local (proven 88-100% accuracy)
_TIER1_LOCAL = {
    "classify", "categorize", "status", "label", "tag", "detect",
    "error type", "error category", "worker status",
    "commit message", "changelog",
}

# Tier 2: Use local if time allows (adequate quality, 10-16s)
_TIER2_LOCAL = {
    "summarize", "summary", "brief", "compress", "shorten", "condense",
    "extract", "parse", "list", "count", "find pattern",
}

# Tier 3: NEVER use local (requires reasoning, creativity, multi-step)
_NEVER_LOCAL = {
    "architect", "design", "refactor", "restructure", "rewrite",
    "debug", "diagnose", "root cause", "investigate", "fix",
    "implement", "write code", "create", "build", "develop", "code",
    "security", "vulnerability", "audit", "review",
    "plan", "strategy", "decompose", "break down",
    "explain", "teach", "document", "why",
    "test", "verify", "validate",
    "improve", "optimize", "enhance",
    "novel", "creative", "innovative",
    "compare", "analyze", "evaluate", "assess",
    "decide", "choose", "recommend",
}


def should_use_local(task_description: str, input_length: int = 0,
                     time_budget_ms: int = 20000) -> dict:
    """Decide whether the local LLM can handle this task.

    Routing logic runs regardless of Ollama availability — callers can
    inspect 'tier' even when use_local is False.

    Returns: {"use_local": bool, "reason": str, "confidence": float, "tier": int}
    """
    available = _is_ollama_up()
    desc = task_description.lower()

    # Check Tier 3 first (hard no)
    for keyword in _NEVER_LOCAL:
        if keyword in desc:
            return {"use_local": False, "reason": f"'{keyword}' requires Claude",
                    "confidence": 0.9, "tier": 3}

    # Check Tier 1 (always yes — if available)
    for keyword in _TIER1_LOCAL:
        if keyword in desc:
            return {"use_local": available, "reason": f"'{keyword}' proven accurate locally",
                    "confidence": 0.95, "tier": 1}

    # Check Tier 2 (yes if time allows AND input not too long AND available)
    for keyword in _TIER2_LOCAL:
        if keyword in desc:
            if input_length > 3000:
                return {"use_local": False,
                        "reason": f"'{keyword}' input too long for reliable local processing",
                        "confidence": 0.7, "tier": 2}
            if time_budget_ms >= 15000:  # Summarization takes ~16s
                return {"use_local": available, "reason": f"'{keyword}' adequate locally",
                        "confidence": 0.7, "tier": 2}
            else:
                return {"use_local": False, "reason": f"'{keyword}' too slow for time budget",
                        "confidence": 0.6, "tier": 2}

    # Input length check for unmatched tasks
    if input_length > 3000:
        return {"use_local": False, "reason": "input too long for reliable local processing",
                "confidence": 0.7, "tier": 0}

    # Default: simple/short tasks → local if available
    if len(desc) < 30 and input_length < 500:
        return {"use_local": available, "reason": "short simple task",
                "confidence": 0.6, "tier": 2}

    # Unknown task type → defer to Claude for safety
    return {"use_local": False, "reason": "unknown task type — defaulting to Claude for quality",
            "confidence": 0.5, "tier": 0}


def generate(prompt: str, model: str = DEFAULT_MODEL,
             max_tokens: int = 500, temperature: float = 0.3,
             timeout_s: float = 15.0) -> dict:
    """Call Ollama generate API. Returns text or fallback."""
    if not _is_ollama_up():
        return {"text": "", "tokens": 0, "duration_ms": 0,
                "model": model, "fallback": True, "error": "Ollama not available"}
    try:
        payload = json.dumps({
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "num_predict": max_tokens,
                "temperature": temperature,
            },
        }).encode()
        req = Request(f"{OLLAMA_URL}/api/generate", data=payload,
                      headers={"Content-Type": "application/json"})
        t0 = time.time()
        resp = urlopen(req, timeout=timeout_s)
        data = json.loads(resp.read())
        duration = int((time.time() - t0) * 1000)
        text = data.get("response", "")
        tokens = data.get("eval_count", len(text) // 4)
        return {
            "text": text.strip(),
            "tokens": tokens,
            "duration_ms": duration,
            "model": model,
            "fallback": False,
        }
    except Exception as e:
        return {"text": "", "tokens": 0, "duration_ms": 0,
                "model": model, "fallback": True, "error": str(e)}


def classify(text: str, categories: list, model: str = FAST_MODEL) -> dict:
    """Classify text into one of the given categories."""
    cat_list = ", ".join(categories)
    prompt = (
        f"Classify the following text into exactly one category.\n"
        f"Categories: {cat_list}\n\n"
        f"Text:\n{text[:1000]}\n\n"
        f"Reply with ONLY the category name, nothing else."
    )
    result = generate(prompt, model=model, max_tokens=20, temperature=0.1, timeout_s=8.0)
    if result["fallback"]:
        return {"category": categories[0], "confidence": 0.0, "fallback": True,
                "duration_ms": 0}

    # Match the response to one of the categories
    response = result["text"].strip().lower()
    best = categories[0]
    best_score = 0.0
    for cat in categories:
        if cat.lower() in response or response in cat.lower():
            best = cat
            best_score = 0.9
            break
    if best_score == 0.0:
        best_score = 0.5  # Got a response but didn't match cleanly

    return {
        "category": best,
        "confidence": best_score,
        "raw_response": result["text"],
        "duration_ms": result["duration_ms"],
        "fallback": False,
    }


def summarize(text: str, max_words: int = 100, model: str = DEFAULT_MODEL) -> dict:
    """Summarize text in max_words words."""
    prompt = (
        f"Summarize the following in under {max_words} words. "
        f"Be concrete and specific — mention file names, function names, actions taken.\n\n"
        f"{text[:3000]}\n\n"
        f"Summary:"
    )
    result = generate(prompt, model=model, max_tokens=max_words * 2, temperature=0.3)
    if result["fallback"]:
        # Heuristic fallback: first 3 non-empty lines
        lines = [l.strip() for l in text.split("\n") if l.strip()][:3]
        return {
            "summary": " ".join(lines)[:max_words * 5],
            "original_length": len(text),
            "duration_ms": 0,
            "fallback": True,
        }
    return {
        "summary": result["text"],
        "original_length": len(text),
        "duration_ms": result["duration_ms"],
        "fallback": False,
    }


# ── CLI entry point for C++ subprocess calls ──────────────────────

def main():
    """Read JSON from stdin, dispatch to function, write JSON to stdout."""
    payload = json.load(sys.stdin)
    action = payload.get("action", "check")

    if action == "check":
        result = check_ollama_available()
    elif action == "ensure_model":
        result = ensure_model(payload.get("model", DEFAULT_MODEL))
    elif action == "generate":
        result = generate(
            payload["prompt"],
            model=payload.get("model", DEFAULT_MODEL),
            max_tokens=payload.get("max_tokens", 500),
            temperature=payload.get("temperature", 0.3),
        )
    elif action == "classify":
        result = classify(
            payload["text"],
            payload["categories"],
            model=payload.get("model", FAST_MODEL),
        )
    elif action == "summarize":
        result = summarize(
            payload["text"],
            max_words=payload.get("max_words", 100),
            model=payload.get("model", DEFAULT_MODEL),
        )
    elif action == "should_use_local":
        result = should_use_local(
            payload.get("task", ""),
            payload.get("input_length", 0),
        )
    else:
        result = {"error": f"Unknown action: {action}", "fallback": True}

    json.dump(result, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
