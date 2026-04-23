from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from functools import lru_cache
from pathlib import Path
from typing import Any


LOW_SIGNAL_TERMS = {
    "a", "an", "and", "as", "at", "be", "briefly", "by", "for", "from", "how",
    "i", "if", "in", "is", "it", "me", "my", "now", "of", "on", "or", "our",
    "please", "show", "that", "the", "this", "to", "us", "what", "with", "you",
}

SYNONYM_GROUPS = (
    ("continue", "resume", "carry", "proceed", "ahead"),
    ("commit", "commit-message", "message"),
    ("push", "publish"),
    ("summarize", "summary", "condense", "recap"),
    ("rewrite", "rephrase", "redraft"),
    ("extract", "pull", "collect"),
    ("classify", "label", "categorize"),
    ("rank", "prioritize", "order"),
    ("test", "pytest", "ctest", "verify", "check", "build"),
    ("diff", "patch", "changes"),
    ("status", "state"),
    ("tools", "tool", "mcp", "plugin", "plugins"),
)

DEEP_INTENT_TERMS = (
    "architecture",
    "broader",
    "careful",
    "carefully",
    "debug",
    "deep",
    "deeper",
    "deeply",
    "disassemble",
    "go broader",
    "go deeper",
    "root cause",
    "review",
    "reverse engineering",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS routing_eval_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL,
    family_id TEXT NOT NULL,
    cheap_model TEXT,
    cheap_effort TEXT,
    strong_model TEXT,
    strong_effort TEXT,
    prompt TEXT NOT NULL,
    cheap_output TEXT,
    strong_output TEXT,
    cheap_ms INTEGER,
    strong_ms INTEGER,
    verdict TEXT NOT NULL,
    notes TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_routing_eval_family ON routing_eval_runs(provider, family_id, created_at DESC);
"""


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _families_path() -> Path:
    return _repo_root() / "config" / "task_routing" / "families.json"


def _routing_db_path() -> Path:
    path = _repo_root() / "artifacts" / "routing" / "task_family_eval.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _connect_db() -> sqlite3.Connection:
    conn = sqlite3.connect(_routing_db_path())
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


@lru_cache(maxsize=1)
def load_families() -> list[dict[str, Any]]:
    payload = json.loads(_families_path().read_text(encoding="utf-8"))
    return list(payload.get("families", []))


def normalize_prompt(text: str) -> str:
    collapsed = re.sub(r"\s+", " ", (text or "").strip().lower())
    collapsed = re.sub(r"[^\w\s'-]+", " ", collapsed)
    collapsed = re.sub(r"\s+", " ", collapsed).strip()
    return collapsed


def has_deep_intent(prompt: str) -> bool:
    normalized = normalize_prompt(prompt)
    if not normalized:
        return False
    for term in DEEP_INTENT_TERMS:
        normalized_term = normalize_prompt(term)
        if " " in normalized_term:
            if normalized_term in normalized:
                return True
            continue
        if re.search(rf"(?<!\w){re.escape(normalized_term)}(?!\w)", normalized):
            return True
    return False


def tokenize(text: str) -> list[str]:
    normalized = normalize_prompt(text)
    tokens = re.findall(r"[a-z0-9']+", normalized)
    cleaned = [token for token in tokens if token not in LOW_SIGNAL_TERMS]
    return cleaned


def _synonym_map() -> dict[str, str]:
    mapping: dict[str, str] = {}
    for group in SYNONYM_GROUPS:
        canonical = group[0]
        for variant in group:
            mapping[variant] = canonical
    return mapping


def expand_tokens(tokens: list[str]) -> set[str]:
    synonym_map = _synonym_map()
    expanded: set[str] = set()
    for token in tokens:
        canonical = synonym_map.get(token, token)
        expanded.add(canonical)
        expanded.add(token)
    return expanded


def _family_terms(family: dict[str, Any]) -> set[str]:
    parts: list[str] = []
    for key in ("aliases", "examples", "description"):
        value = family.get(key)
        if isinstance(value, list):
            parts.extend(str(item) for item in value)
        elif isinstance(value, str):
            parts.append(value)
    return expand_tokens(tokenize(" ".join(parts)))


def _provider_policy(family: dict[str, Any], provider: str) -> str:
    policies = family.get("provider_policy")
    if isinstance(policies, dict):
        value = policies.get(provider)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "standard"


def _lexical_score(prompt_tokens: set[str], family_terms: set[str]) -> float:
    if not prompt_tokens or not family_terms:
        return 0.0
    intersection = len(prompt_tokens & family_terms)
    union = len(prompt_tokens | family_terms)
    if union <= 0:
        return 0.0
    return intersection / union


def _phrase_bonus(normalized_prompt: str, family: dict[str, Any]) -> tuple[float, str]:
    for alias in family.get("aliases", []):
        normalized_alias = normalize_prompt(str(alias))
        if not normalized_alias:
            continue
        if normalized_prompt == normalized_alias:
            return 1.0, "exact"
        if normalized_alias in normalized_prompt:
            return 0.92, "alias-substring"
    for example in family.get("examples", []):
        normalized_example = normalize_prompt(str(example))
        if normalized_example and normalized_example in normalized_prompt:
            return 0.9, "example-substring"
    return 0.0, ""


def _embedding_score(prompt: str, family: dict[str, Any]) -> tuple[float, str]:
    if os.environ.get("WIZARD_ROUTING_USE_EMBEDDINGS", "0") == "0":
        return 0.0, ""
    try:
        import embedding_utils  # type: ignore
    except Exception:
        return 0.0, ""
    if not embedding_utils.embedding_available():
        return 0.0, ""
    query = embedding_utils.embed_text(prompt)
    if query is None:
        return 0.0, ""
    family_text = " ".join(str(item) for item in family.get("examples", [])[:4] + family.get("aliases", [])[:4])
    candidate = embedding_utils.embed_text(family_text)
    if candidate is None:
        return 0.0, ""
    try:
        score = float(embedding_utils.cosine_similarity(query, candidate))
    except Exception:
        return 0.0, ""
    return score, "embedding"


def classify_prompt(prompt: str, *, provider: str) -> dict[str, Any]:
    normalized = normalize_prompt(prompt)
    prompt_tokens = expand_tokens(tokenize(prompt))
    best: dict[str, Any] = {
        "family_id": "",
        "class": "standard",
        "confidence": 0.0,
        "match_kind": "fallback",
        "reasons": ["no-family-match"],
        "promotion_source": "",
    }
    for family in load_families():
        policy = _provider_policy(family, provider)
        if not policy:
            continue
        phrase_score, phrase_kind = _phrase_bonus(normalized, family)
        lexical_score = _lexical_score(prompt_tokens, _family_terms(family))
        embedding_score, embedding_kind = _embedding_score(prompt, family)
        score = max(phrase_score, lexical_score, embedding_score)
        if score < 0.18:
            continue
        match_kind = phrase_kind or ("embedding" if embedding_kind else "lexical")
        reasons = [match_kind]
        if lexical_score:
            reasons.append(f"lexical={lexical_score:.2f}")
        if phrase_score:
            reasons.append(f"phrase={phrase_score:.2f}")
        if embedding_score:
            reasons.append(f"embedding={embedding_score:.2f}")
        if score > float(best.get("confidence", 0.0)):
            best = {
                "family_id": str(family.get("id") or ""),
                "class": policy,
                "confidence": round(score, 4),
                "match_kind": match_kind,
                "reasons": reasons,
                "promotion_source": str(family.get("promotion_source") or ""),
            }
    return best


def list_families(provider: str | None = None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for family in load_families():
        row = dict(family)
        if provider:
            row["provider_policy"] = _provider_policy(family, provider)
        rows.append(row)
    return rows


def record_eval_run(
    *,
    provider: str,
    family_id: str,
    cheap_model: str,
    cheap_effort: str,
    strong_model: str,
    strong_effort: str,
    prompt: str,
    cheap_output: str,
    strong_output: str,
    cheap_ms: int,
    strong_ms: int,
    verdict: str,
    notes: str = "",
) -> None:
    conn = _connect_db()
    try:
        conn.execute(
            "insert into routing_eval_runs (provider, family_id, cheap_model, cheap_effort, strong_model, strong_effort, prompt, cheap_output, strong_output, cheap_ms, strong_ms, verdict, notes, created_at) "
            "values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                provider,
                family_id,
                cheap_model,
                cheap_effort,
                strong_model,
                strong_effort,
                prompt,
                cheap_output,
                strong_output,
                int(cheap_ms),
                int(strong_ms),
                verdict,
                notes,
                int(time.time()),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def family_eval_stats(provider: str) -> list[dict[str, Any]]:
    conn = _connect_db()
    try:
        rows = conn.execute(
            "select family_id, count(*) as runs, "
            "sum(case when verdict='pass' then 1 else 0 end) as passes, "
            "sum(case when verdict='fail' then 1 else 0 end) as fails, "
            "sum(case when verdict='inconclusive' then 1 else 0 end) as inconclusive, "
            "avg(cheap_ms) as avg_cheap_ms, avg(strong_ms) as avg_strong_ms "
            "from routing_eval_runs where provider = ? group by family_id order by passes desc, runs desc, family_id asc",
            (provider,),
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]
