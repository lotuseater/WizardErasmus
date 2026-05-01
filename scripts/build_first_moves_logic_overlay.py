#!/usr/bin/env python3
"""Build optional Prolog/ProbLog overlay data for first_moves.

This script is the relaxed/background path. It may call SWI-Prolog and ProbLog
while regenerating cache artifacts. The predictor can also run bounded live
reasoning when explicitly enabled, but this builder remains the preferred path
for expensive or many-project logic refreshes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


REPO = Path(__file__).resolve().parent.parent
DATA = REPO / "data"
DEFAULT_CORPUS = DATA / "first_moves_corpus.jsonl"
DEFAULT_INDEX = DATA / "first_moves_index.json"
DEFAULT_COOCCUR = DATA / "first_moves_cooccurrence.json"
DEFAULT_OUT = DATA / "first_moves_logic_overlay.json"
MCP_SRC = REPO / "src" / "mcp"

MAX_PROJECTS = 0
MAX_CANDIDATES = 64
SWI_TIMEOUT_SECONDS = 10
PROBLOG_TIMEOUT_SECONDS = 10
SOURCE_EXTENSIONS = {
    ".py", ".cpp", ".cc", ".cxx", ".c", ".h", ".hpp", ".hh",
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".rs", ".go", ".cs",
    ".java", ".kt", ".md", ".toml", ".json", ".yaml", ".yml",
}
SKIP_DIRS = {
    ".git", ".hg", ".svn", ".cache", ".claude", ".codex", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".venv", "venv", "env", "__pycache__",
    "build", "dist", "node_modules", "third_party", "vendor",
}
SCAN_ROOTS = (
    "src", "source", "lib", "libs", "pkg", "internal", "core", "c_core",
    "tools", "scripts", "tests", "test", "docs",
)
_FIRST_MOVES_DB_MODULE: Any | None | bool = None
_MOVE_PREDICTOR_MODULE: Any | None | bool = None
_LOW_SIGNAL_PATH_TAGS = {
    "c", "d", "users", "documents", "github", "repos", "repo", "workspace",
}


def _env_int(name: str, fallback: int, *, minimum: int = 1) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return fallback
    try:
        value = int(raw)
    except Exception:
        return fallback
    return max(minimum, value)


def _default_swi_timeout_seconds() -> int:
    return _env_int(
        "WIZARD_FIRST_MOVES_LOGIC_REFRESH_SWI_TIMEOUT_SECONDS",
        SWI_TIMEOUT_SECONDS,
    )


def _default_problog_timeout_seconds() -> int:
    return _env_int(
        "WIZARD_FIRST_MOVES_LOGIC_REFRESH_PROBLOG_TIMEOUT_SECONDS",
        PROBLOG_TIMEOUT_SECONDS,
    )


def _move_predictor_module() -> Any | None:
    global _MOVE_PREDICTOR_MODULE
    if _MOVE_PREDICTOR_MODULE is False:
        return None
    if _MOVE_PREDICTOR_MODULE is not None:
        return _MOVE_PREDICTOR_MODULE
    try:
        src = str(MCP_SRC)
        if src not in sys.path:
            sys.path.insert(0, src)
        import move_predictor  # type: ignore
    except Exception:
        _MOVE_PREDICTOR_MODULE = False
        return None
    _MOVE_PREDICTOR_MODULE = move_predictor
    return move_predictor


def _norm(path: str | None) -> str:
    if not path:
        return ""
    try:
        return os.path.normcase(os.path.normpath(path))
    except Exception:
        return path


def _project_key(path: str | None) -> str:
    return _norm(path)


def _first_moves_db_module() -> Any | None:
    global _FIRST_MOVES_DB_MODULE
    if _FIRST_MOVES_DB_MODULE is False:
        return None
    if _FIRST_MOVES_DB_MODULE is not None:
        return _FIRST_MOVES_DB_MODULE
    try:
        src = str(MCP_SRC)
        if src not in sys.path:
            sys.path.insert(0, src)
        import first_moves_db  # type: ignore
    except Exception:
        _FIRST_MOVES_DB_MODULE = False
        return None
    _FIRST_MOVES_DB_MODULE = first_moves_db
    return first_moves_db


def _repo_fingerprint(project_root: str) -> str | None:
    predictor = _move_predictor_module()
    if predictor is not None:
        try:
            fingerprint = predictor._repo_fingerprint(project_root)
            if fingerprint:
                return str(fingerprint)
        except Exception:
            pass
    shared = _first_moves_db_module()
    if shared is not None:
        try:
            fingerprint = shared._repo_fingerprint(project_root)
            if fingerprint:
                return str(fingerprint)
        except Exception:
            pass
    root = Path(project_root)
    if not root.is_dir():
        return None
    try:
        head = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        dirty = subprocess.run(
            ["git", "-C", str(root), "diff", "--name-only", "HEAD", "--"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if head.returncode == 0:
            dirty_names = sorted(
                line.strip().replace("\\", "/")
                for line in dirty.stdout.splitlines()
                if line.strip()
            )
            payload = "\n".join([
                "git",
                head.stdout.strip(),
                str(len(dirty_names)),
                *dirty_names[:200],
            ])
            return hashlib.sha1(payload.encode("utf-8", errors="ignore")).hexdigest()
    except Exception:
        pass
    latest = 0.0
    count = 0
    try:
        for path in _current_repo_candidates(root, max_files=2500):
            count += 1
            try:
                latest = max(latest, Path(path).stat().st_mtime)
            except OSError:
                pass
        payload = f"mtime:{count}:{latest:.6f}:{root}"
        return hashlib.sha1(payload.encode("utf-8", errors="ignore")).hexdigest()
    except Exception:
        return None


def _repo_head_fingerprint(project_root: str) -> str | None:
    predictor = _move_predictor_module()
    if predictor is not None:
        try:
            fingerprint = predictor._repo_head_fingerprint(project_root)
            if fingerprint:
                return str(fingerprint)
        except Exception:
            pass
    shared = _first_moves_db_module()
    if shared is not None:
        try:
            fingerprint = shared._repo_head_fingerprint(project_root)
            if fingerprint:
                return str(fingerprint)
        except Exception:
            pass
    root = Path(project_root)
    if not root.is_dir():
        return None
    try:
        head = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if head.returncode != 0:
            return None
        payload = "\n".join(["git-head", head.stdout.strip()])
        return hashlib.sha1(payload.encode("utf-8", errors="ignore")).hexdigest()
    except Exception:
        return None


def _safe_atom(text: str, prefix: str = "p") -> str:
    out = []
    for ch in text.lower():
        if ch.isalnum():
            out.append(ch)
        else:
            out.append("_")
    atom = "".join(out).strip("_")
    if not atom or atom[0].isdigit():
        atom = f"{prefix}_{atom}"
    return atom[:96]


def _path_for_tags(path: str, project_root: str | None = None) -> str:
    if project_root:
        try:
            rel = Path(path).resolve(strict=False).relative_to(
                Path(project_root).resolve(strict=False)
            )
            return rel.as_posix()
        except Exception:
            pass
    return path.replace("\\", "/")


def _tags_for_path(path: str, project_root: str | None = None) -> set[str]:
    lower = _path_for_tags(path, project_root).replace("\\", "/").lower()
    stem = Path(lower).stem.replace("-", "_")
    pieces = set(
        token for chunk in lower.replace(".", "_").split("/")
        for token in chunk.replace("-", "_").split("_")
        if token and ":" not in token and token not in _LOW_SIGNAL_PATH_TAGS
    )
    tags = set(pieces)
    for token in (
        "memory", "logic", "problog", "prolog", "bridge", "solver",
        "probability", "orchestration", "evidence", "fusion", "team",
        "hook", "hooks", "cache", "preflight", "test", "tests",
        "retrieval", "search", "ingestion", "backend", "graph", "mcp",
        "model", "tracing", "tool", "execution", "pipeline", "analysis",
        "report", "runner", "core",
    ):
        if token in lower:
            tags.add(token)
    if stem:
        tags.add(stem)
    if any(part in lower for part in ("/tests/", "/test_")):
        tags.add("test")
    if lower.endswith((".h", ".hpp", ".pyi")):
        tags.add("interface")
    if lower.endswith((".cpp", ".c", ".py")):
        tags.add("implementation")
    return tags


def _candidate_path_for_project(project: str, path: str) -> str:
    if not path:
        return ""
    root = Path(project)
    raw = Path(path)
    candidate = raw if raw.is_absolute() else root / raw
    try:
        candidate_resolved = candidate.resolve(strict=False)
        root_resolved = root.resolve(strict=False)
        candidate_resolved.relative_to(root_resolved)
    except Exception:
        return ""
    return _norm(str(candidate_resolved))


def _dedupe_project_counter(project: str, counter: Counter) -> Counter:
    deduped: Counter = Counter()
    for path, count in counter.items():
        candidate = _candidate_path_for_project(project, str(path))
        if candidate:
            deduped[candidate] += count
    return deduped


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _load_corpus(path: Path) -> list[dict]:
    rows: list[dict] = []
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    rows.append(json.loads(line))
                except Exception:
                    continue
    except OSError:
        pass
    return rows


def _candidate_paths(index: dict, cooccur: dict, corpus: list[dict]) -> dict[str, Counter]:
    by_project: dict[str, Counter] = defaultdict(Counter)
    for project, reads in (index.get("top_reads_per_project") or {}).items():
        key = _project_key(project)
        for i, entry in enumerate(reads or []):
            path = _norm(entry.get("path"))
            if path:
                by_project[key][path] += max(1, 30 - i)
            for partner in cooccur.get(path, []) if isinstance(cooccur, dict) else []:
                if isinstance(partner, dict) and partner.get("partner"):
                    by_project[key][_norm(partner["partner"])] += int(partner.get("count") or 1)
    for row in corpus:
        project = _project_key(row.get("project_root"))
        if not project:
            continue
        for call in row.get("tool_calls") or []:
            if call.get("name") != "Read":
                continue
            path = _norm((call.get("input") or {}).get("file_path"))
            if path:
                by_project[project][path] += 1
    return by_project


def _current_repo_candidates(project_root: Path, *, max_files: int = 800) -> Counter:
    """Fresh filesystem candidates for a repo that may have refactored.

    Corpus/index data can lag behind large refactors. This scan is bounded and
    intentionally structural: it adds current files as candidate facts for the
    offline reasoners, but live prediction still decides whether to consume the
    resulting overlay JSON.
    """
    counter: Counter = Counter()
    try:
        root = project_root.resolve()
    except OSError:
        root = project_root
    if not root.is_dir():
        return counter
    for name in ("AGENTS.md", "CLAUDE.md", "README.md", "pyproject.toml",
                 "package.json", "Cargo.toml", "CMakeLists.txt"):
        path = root / name
        if path.is_file():
            counter[_norm(str(path))] += 12
    scan_bases = [root / name for name in SCAN_ROOTS if (root / name).is_dir()]
    if not scan_bases:
        scan_bases = [root]
    seen = 0
    for base in scan_bases:
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [
                d for d in dirnames
                if d not in SKIP_DIRS and not d.startswith(".")
            ]
            for filename in filenames:
                if seen >= max_files:
                    return counter
                path = Path(dirpath) / filename
                if path.suffix.lower() not in SOURCE_EXTENSIONS:
                    continue
                tags = _tags_for_path(str(path), str(root))
                weight = 2
                if tags & {"bridge", "memory", "retrieval", "cache", "preflight", "logic"}:
                    weight += 6
                if "interface" in tags:
                    weight += 4
                if "implementation" in tags:
                    weight += 3
                if "test" in tags:
                    weight -= 1
                counter[_norm(str(path))] += max(1, weight)
                seen += 1
    return counter


def _run_swi(
    project: str,
    candidates: list[str],
    swipl: str | None,
    *,
    timeout_seconds: int = SWI_TIMEOUT_SECONDS,
) -> tuple[set[str], dict]:
    if not swipl:
        return set(), {"status": "unavailable"}
    atom_by_path: dict[str, str] = {}
    used: set[str] = set()
    facts: list[str] = []
    for i, path in enumerate(candidates):
        atom = _safe_atom(f"{i}_{path}")
        while atom in used:
            atom = f"{atom}_{i}"
        used.add(atom)
        atom_by_path[path] = atom
        facts.append(f"candidate({atom}).")
        facts.append(f"stem({atom}, {_safe_atom(Path(path).stem, 's')}).")
        for tag in sorted(_tags_for_path(path, project)):
            facts.append(f"tag({atom}, {_safe_atom(tag, 't')}).")
    preamble = r"""
:- discontiguous candidate/1.
:- discontiguous stem/2.
:- discontiguous tag/2.
"""
    rules = r"""
companion(A,B) :- tag(A,interface), tag(B,implementation), stem(A,Stem), stem(B,Stem), A \= B.
important(P) :- tag(P,bridge).
important(P) :- tag(P,memory).
important(P) :- tag(P,retrieval).
important(P) :- tag(P,cache).
important(P) :- tag(P,preflight).
important(P) :- companion(_, P).
noise(P) :- tag(P,test), \+ tag(P,first), \+ tag(P,coverage).
selected(P) :- candidate(P), important(P), \+ noise(P).
print_selected :- call_with_time_limit(2, forall(selected(P), writeln(P))).
:- initialization(print_selected, main).
"""
    with tempfile.TemporaryDirectory(prefix="first_moves_swi_") as tmp:
        model = Path(tmp) / "overlay.pl"
        model.write_text(preamble + "\n".join(facts) + "\n" + rules, encoding="utf-8")
        started = time.time()
        try:
            proc = subprocess.run(
                [swipl, "-q", "-f", "none", "-s", str(model)],
                capture_output=True,
                text=True,
                timeout=max(1, int(timeout_seconds)),
                check=False,
            )
        except subprocess.TimeoutExpired:
            return set(), {"status": "timeout", "elapsed_ms": int((time.time() - started) * 1000)}
    reverse = {atom: path for path, atom in atom_by_path.items()}
    selected = {
        reverse[line.strip()]
        for line in proc.stdout.splitlines()
        if line.strip() in reverse
    }
    return selected, {
        "status": "ok" if proc.returncode == 0 else "error",
        "returncode": proc.returncode,
        "elapsed_ms": int((time.time() - started) * 1000),
        "stderr": proc.stderr[:500],
    }


def _run_problog(
    project: str,
    candidates: list[str],
    *,
    timeout_seconds: int = PROBLOG_TIMEOUT_SECONDS,
) -> tuple[dict[str, float], dict]:
    atom_by_path: dict[str, str] = {}
    used: set[str] = set()
    lines: list[str] = []
    for i, path in enumerate(candidates):
        atom = _safe_atom(f"{i}_{path}")
        while atom in used:
            atom = f"{atom}_{i}"
        used.add(atom)
        atom_by_path[path] = atom
        tags = _tags_for_path(path, project)
        probs = [0.35]
        if tags & {"memory", "retrieval", "logic", "bridge", "cache", "preflight"}:
            probs.append(0.68)
        if tags & {"implementation", "interface"}:
            probs.append(0.52)
        if "test" in tags and not (tags & {"coverage", "first"}):
            probs.append(0.18)
        for j, prob in enumerate(probs):
            lines.append(f"{prob:.2f}::signal({atom}, e_{j}).")
        lines.append(f"relevant({atom}) :- signal({atom}, _).")
        lines.append(f"query(relevant({atom})).")
    payload = "\n".join(lines)
    code = """
import json, sys
from problog import get_evaluatable
from problog.program import PrologString
model = sys.stdin.read()
result = get_evaluatable().create_from(PrologString(model)).evaluate()
print(json.dumps({str(k): float(v) for k, v in result.items()}))
"""
    started = time.time()
    try:
        proc = subprocess.run(
            [sys.executable, "-c", code],
            input=payload,
            capture_output=True,
            text=True,
            timeout=max(1, int(timeout_seconds)),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {}, {"status": "timeout", "elapsed_ms": int((time.time() - started) * 1000)}
    if proc.returncode != 0:
        return {}, {
            "status": "error",
            "returncode": proc.returncode,
            "elapsed_ms": int((time.time() - started) * 1000),
            "stderr": proc.stderr[:500],
        }
    try:
        raw = json.loads(proc.stdout)
    except Exception:
        raw = {}
    reverse = {atom: path for path, atom in atom_by_path.items()}
    scores: dict[str, float] = {}
    for key, score in raw.items():
        atom = str(key)
        if atom.startswith("relevant(") and atom.endswith(")"):
            atom = atom[len("relevant("):-1]
        if atom in reverse:
            scores[reverse[atom]] = float(score)
    return scores, {"status": "ok", "elapsed_ms": int((time.time() - started) * 1000)}


def build_overlay(corpus_path: Path, index_path: Path, cooccur_path: Path, *,
                  max_projects: int = MAX_PROJECTS,
                  max_candidates: int = MAX_CANDIDATES,
                  project_roots: list[Path] | None = None,
                  swi_timeout_seconds: int | None = None,
                  problog_timeout_seconds: int | None = None) -> dict:
    if swi_timeout_seconds is None:
        swi_timeout_seconds = _default_swi_timeout_seconds()
    if problog_timeout_seconds is None:
        problog_timeout_seconds = _default_problog_timeout_seconds()
    corpus = _load_corpus(corpus_path)
    index = _load_json(index_path)
    cooccur = _load_json(cooccur_path)
    by_project = _candidate_paths(index, cooccur, corpus)
    fresh_projects_added = 0
    for root in project_roots or []:
        counter = _current_repo_candidates(root)
        if not counter:
            continue
        key = _project_key(str(root))
        before = set(_dedupe_project_counter(key, by_project.get(key, Counter())).keys())
        by_project[key].update(counter)
        after = set(_dedupe_project_counter(key, by_project[key]).keys())
        if after - before:
            fresh_projects_added += 1
    by_project = {
        project: deduped
        for project, counter in by_project.items()
        if (deduped := _dedupe_project_counter(project, counter))
    }
    swipl = shutil.which("swipl")
    projects: dict[str, dict] = {}
    stats = {
        "projects_seen": len(by_project),
        "projects_written": 0,
        "fresh_projects_added": fresh_projects_added,
        "swi": {"available": bool(swipl), "timeouts": 0, "errors": 0},
        "problog": {"available": False, "timeouts": 0, "errors": 0},
    }
    try:
        import problog  # type: ignore  # noqa: F401
        stats["problog"]["available"] = True
    except Exception:
        stats["problog"]["available"] = False
    items = sorted(by_project.items(), key=lambda kv: -sum(kv[1].values()))
    if max_projects:
        items = items[:max_projects]
    for project, counter in items:
        candidates = [path for path, _count in counter.most_common(max_candidates)]
        swi_selected, swi_status = _run_swi(
            project,
            candidates,
            swipl,
            timeout_seconds=swi_timeout_seconds,
        )
        if swi_status.get("status") == "timeout":
            stats["swi"]["timeouts"] += 1
        elif swi_status.get("status") == "error":
            stats["swi"]["errors"] += 1
        if stats["problog"]["available"]:
            problog_scores, problog_status = _run_problog(
                project,
                candidates,
                timeout_seconds=problog_timeout_seconds,
            )
        else:
            problog_scores, problog_status = {}, {"status": "unavailable"}
        if problog_status.get("status") == "timeout":
            stats["problog"]["timeouts"] += 1
        elif problog_status.get("status") == "error":
            stats["problog"]["errors"] += 1
        path_priors = []
        total = max(sum(counter.values()), 1)
        for path in candidates:
            freq_score = min(0.18, counter[path] / total * 1.4)
            logic_score = 0.55 if path in swi_selected else 0.0
            prob = problog_scores.get(path, 0.0)
            if prob >= 0.85:
                prob_score = prob * 0.38
            elif prob >= 0.65:
                prob_score = prob * 0.26
            else:
                prob_score = 0.0
            score = min(1.0, freq_score + logic_score + prob_score)
            tags = sorted(_tags_for_path(path, project))
            reasons = ["offline logic overlay"]
            if path in swi_selected:
                reasons.append("SWI selected")
            if path in problog_scores:
                reasons.append(f"ProbLog p={problog_scores[path]:.2f}")
            path_priors.append({
                "path": path,
                "score": round(score, 4),
                "tags": tags[:12],
                "reason": "; ".join(reasons),
            })
        path_priors.sort(key=lambda entry: -float(entry["score"]))
        projects[project] = {
            "repo_fingerprint": _repo_fingerprint(project),
            "repo_head_fingerprint": _repo_head_fingerprint(project),
            "path_priors": path_priors[:max_candidates],
            "logic_reasons": {
                "swi": swi_status,
                "problog": problog_status,
            },
        }
        stats["projects_written"] += 1
    return {
        "version": 1,
        "generated_at": int(time.time()),
        "source": {
            "corpus": str(corpus_path),
            "index": str(index_path),
            "cooccurrence": str(cooccur_path),
        },
        "stats": stats,
        "projects": projects,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    parser.add_argument("--cooccurrence", type=Path, default=DEFAULT_COOCCUR)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--max-projects", type=int, default=MAX_PROJECTS)
    parser.add_argument("--max-candidates", type=int, default=MAX_CANDIDATES)
    parser.add_argument("--swi-timeout-seconds", type=int, default=_default_swi_timeout_seconds())
    parser.add_argument("--problog-timeout-seconds", type=int, default=_default_problog_timeout_seconds())
    parser.add_argument(
        "--project-root",
        type=Path,
        action="append",
        default=[],
        help="add fresh filesystem candidates from this repo root; repeatable",
    )
    args = parser.parse_args(argv)
    overlay = build_overlay(
        args.corpus,
        args.index,
        args.cooccurrence,
        max_projects=args.max_projects,
        max_candidates=args.max_candidates,
        project_roots=args.project_root,
        swi_timeout_seconds=args.swi_timeout_seconds,
        problog_timeout_seconds=args.problog_timeout_seconds,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(overlay, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(overlay.get("stats") or {}, indent=2))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
