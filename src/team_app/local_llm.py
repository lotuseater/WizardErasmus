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
import sys
import time
from urllib.request import urlopen, Request
from urllib.error import URLError

OLLAMA_URL = "http://localhost:11434"
DEFAULT_MODEL = "qwen2.5-coder:3b"
FAST_MODEL = "qwen2.5-coder:3b"  # Use same model until llama3.2:1b is pulled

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
    """Fast cached check — re-probes every 30s."""
    global _ollama_available, _ollama_checked_at
    now = time.time()
    if _ollama_available is not None and (now - _ollama_checked_at) < 30:
        return _ollama_available
    status = check_ollama_available()
    _ollama_available = status["available"]
    _ollama_checked_at = now
    return _ollama_available



# ── Self-assessment: decide when local LLM should handle a task ───

# Tasks the local model handles well (fast, accurate enough)
_GOOD_FOR_LOCAL = {
    "classify", "categorize", "status", "label", "tag",
    "summarize", "summary", "brief", "compress", "shorten",
    "commit message", "changelog",
    "extract", "parse", "list files", "find pattern",
    "simple", "trivial", "straightforward",
}

# Tasks that need Claude (too complex for 3B model)
_NEEDS_CLOUD = {
    "architect", "design", "refactor", "restructure",
    "debug", "diagnose", "root cause", "investigate",
    "implement", "write code", "create", "build", "develop",
    "security", "vulnerability", "audit",
    "review", "quality", "improve",
    "plan", "strategy", "decompose",
    "explain", "teach", "document",
    "test", "verify", "validate",
    "novel", "creative", "innovative",
}


def should_use_local(task_description: str, input_length: int = 0) -> dict:
    """Decide whether the local LLM can handle this task or if Claude should.

    Heuristic scoring (no LLM call needed — this must be instant):
    - Short classification/summarization tasks → local
    - Long complex reasoning/implementation → cloud
    - Very short input (<100 chars) → local can handle
    - Very long input (>5000 chars) → local may struggle with context

    Returns: {"use_local": bool, "reason": str, "confidence": float}
    """
    desc = task_description.lower()

    # Score for local vs cloud
    local_score = 0
    cloud_score = 0

    for keyword in _GOOD_FOR_LOCAL:
        if keyword in desc:
            local_score += 1

    for keyword in _NEEDS_CLOUD:
        if keyword in desc:
            cloud_score += 1

    # Input length heuristics
    if input_length < 200:
        local_score += 1  # Short input is easy for local
    elif input_length > 5000:
        cloud_score += 1  # Long context may overwhelm small model

    # If task description itself is short, it's likely a simple task
    if len(desc) < 50:
        local_score += 1

    # Decision
    if cloud_score > local_score:
        return {
            "use_local": False,
            "reason": "task too complex for local model",
            "confidence": min(0.95, 0.5 + 0.1 * (cloud_score - local_score)),
        }
    elif local_score > 0:
        return {
            "use_local": True,
            "reason": "task suitable for local model",
            "confidence": min(0.95, 0.5 + 0.1 * (local_score - cloud_score)),
        }
    else:
        # Default: use local for efficiency, Claude as backup
        return {
            "use_local": True,
            "reason": "defaulting to local for efficiency",
            "confidence": 0.5,
        }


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
