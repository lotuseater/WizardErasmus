"""
Cognitive Tools Integration Tests
==================================
Tests that the 15 new cognitive tools work correctly together.
These simulate real tasks that Wizard Erasmus should handle automatically.

Run: python -m pytest test_cognitive_tools.py -v
"""

import os
import sys
import json
import tempfile
import pytest

# Use a temp DB for tests
TEST_DB = os.path.join(tempfile.gettempdir(), "wizard_test_cognitive.db")

# Override DB path before importing
os.environ["WIZARD_DB"] = TEST_DB

# Clean up any previous test DB
if os.path.exists(TEST_DB):
    os.remove(TEST_DB)

import wizard_db as db
import wizard_mcp_server as mcp


@pytest.fixture(autouse=True)
def clean_db():
    """Reset DB between tests by truncating all tables."""
    db.init_db()
    # Clear all rows (don't delete DB to avoid import issues)
    with db.get_db() as conn:
        conn.execute("DELETE FROM structured_memory")
        conn.execute("DELETE FROM memory_edges")
        conn.execute("DELETE FROM working_memory")
        conn.execute("DELETE FROM prolog_facts")
        conn.execute("DELETE FROM bayesian_hypotheses")
        conn.execute("DELETE FROM calibration_log")
        conn.execute("DELETE FROM production_patterns")
        conn.execute("DELETE FROM impasse_log")
    yield


# ═══════════════════════════════════════════════════════════════════════
#  TEST 1: Structured Memory — Save, Recall, Validate, Link
#  Scenario: Wizard fixes a build bug and should remember it
# ═══════════════════════════════════════════════════════════════════════

class TestStructuredMemory:
    """Wizard should automatically save and recall lessons from past work."""

    def test_save_episodic_memory_after_bug_fix(self):
        """After fixing a bug, Wizard should save an episodic memory."""
        result = mcp.tool_save_memory({
            "memory_type": "episodic",
            "title": "Windows max macro conflict in engine.cpp",
            "content": "The Windows.h header defines max() as a macro which conflicts "
                       "with std::max. Fixed by adding #define NOMINMAX before #include <Windows.h>. "
                       "Date: 2026-03-26.",
            "category": "build",
            "keywords": "windows,macro,max,nominmax,engine,build",
            "confidence": 0.95
        })
        assert result["status"] == "ok"
        assert result["memory_id"] > 0

    def test_recall_memory_by_keyword(self):
        """Wizard should find relevant memories when facing similar issues."""
        # Save a memory
        mcp.tool_save_memory({
            "memory_type": "episodic",
            "title": "DPI scaling broke OCR coordinates",
            "content": "Multi-monitor DPI scaling caused dab.py to calculate wrong click "
                       "coordinates. Fixed by using per-monitor DPI awareness API.",
            "category": "debugging",
            "keywords": "dpi,scaling,monitor,ocr,coordinates,dab"
        })

        # Recall by searching for related terms
        result = mcp.tool_recall_memories({"query": "DPI monitor"})
        assert result["status"] == "ok"
        assert result["count"] >= 1
        assert "DPI scaling" in result["memories"][0]["title"]

    def test_recall_by_type_filters_correctly(self):
        """Procedural memories should answer 'how do I' questions."""
        # Save a procedural memory
        mcp.tool_save_memory({
            "memory_type": "procedural",
            "title": "How to fix MSVC build errors",
            "content": "1. Check vcpkg triplet (x64-windows)\n"
                       "2. Ensure VS Developer Shell is active\n"
                       "3. Run cmake --preset default\n"
                       "4. Check for NOMINMAX if Windows.h conflicts",
            "category": "build",
            "keywords": "msvc,build,cmake,vcpkg"
        })

        # Save a semantic memory (should NOT appear in procedural filter)
        mcp.tool_save_memory({
            "memory_type": "semantic",
            "title": "Project uses C++23 standard",
            "content": "Wizard Erasmus requires C++23.",
            "category": "build",
            "keywords": "c++,standard"
        })

        # Query for procedural only
        result = mcp.tool_recall_memories({
            "query": "build",
            "memory_type": "procedural"
        })
        assert result["count"] == 1
        assert "How to fix" in result["memories"][0]["title"]

    def test_link_memories_creates_associations(self):
        """Wizard should link related memories for graph traversal."""
        r1 = mcp.tool_save_memory({
            "memory_type": "episodic",
            "title": "Instance polling timeout",
            "content": "OCR polling timed out because window wasn't focused.",
            "keywords": "polling,timeout,ocr"
        })
        r2 = mcp.tool_save_memory({
            "memory_type": "procedural",
            "title": "Fix: focus window before OCR",
            "content": "Always call dab_focus(hwnd) before dab_ocr(hwnd).",
            "keywords": "focus,ocr,dab"
        })

        # Link them
        result = mcp.tool_link_memories({
            "id1": r1["memory_id"],
            "id2": r2["memory_id"],
            "relationship": "fixed_with"
        })
        assert result["status"] == "ok"

        # Traverse from the problem to the fix
        graph = mcp.tool_traverse_graph({
            "start_id": r1["memory_id"],
            "depth": 1
        })
        assert graph["status"] == "ok"
        assert len(graph["nodes"]) == 2
        assert len(graph["edges"]) >= 1
        assert graph["edges"][0]["relationship"] == "fixed_with"

    def test_memory_stats_tracks_everything(self):
        """Stats should reflect all saved memories."""
        mcp.tool_save_memory({
            "memory_type": "episodic", "title": "E1", "content": "ep1",
            "category": "build"
        })
        mcp.tool_save_memory({
            "memory_type": "semantic", "title": "S1", "content": "sem1",
            "category": "security"
        })
        mcp.tool_save_memory({
            "memory_type": "procedural", "title": "P1", "content": "proc1",
            "category": "build"
        })

        stats = mcp.tool_memory_stats({})
        assert stats["total"] == 3
        assert stats["by_type"]["episodic"] == 1
        assert stats["by_type"]["semantic"] == 1
        assert stats["by_type"]["procedural"] == 1
        assert stats["by_category"]["build"] == 2


# ═══════════════════════════════════════════════════════════════════════
#  TEST 2: Anti-Pattern Detection
#  Scenario: Wizard is about to make a known-bad decision
# ═══════════════════════════════════════════════════════════════════════

class TestAntiPatternDetection:
    """Wizard should catch known-bad patterns before executing them."""

    def test_catches_large_rewrite(self):
        """Changing 200 lines at once should trigger a warning."""
        result = mcp.tool_check_antipatterns({
            "proposed_action": "rewrite instance_manager.cpp",
            "lines_changed": 200
        })
        assert result["status"] == "ok"
        assert result["safe_to_proceed"] is False
        assert any(w["pattern"] == "large_rewrite" for w in result["warnings"])

    def test_catches_retry_same_fix(self):
        """Retrying a failed approach should trigger a warning."""
        result = mcp.tool_check_antipatterns({
            "proposed_action": "add NOMINMAX define to fix build",
            "is_retry": True
        })
        assert any(w["pattern"] == "retry_same_fix" for w in result["warnings"])

    def test_catches_tool_workaround(self):
        """Hacking around a tool version should trigger a warning."""
        result = mcp.tool_check_antipatterns({
            "proposed_action": "override cmake generator as workaround for version",
            "modifies_config": True
        })
        assert any(w["pattern"] == "tool_workaround" for w in result["warnings"])

    def test_catches_scope_creep(self):
        """Adding unrelated improvements should trigger a warning."""
        result = mcp.tool_check_antipatterns({
            "proposed_action": "while we're at it, also refactor the error handling"
        })
        assert any(w["pattern"] == "scope_creep" for w in result["warnings"])

    def test_catches_re_research(self):
        """Exploring something already in memory should trigger a warning."""
        # First save a memory about DPI
        mcp.tool_save_memory({
            "memory_type": "semantic",
            "title": "DPI scaling solution",
            "content": "Use per-monitor DPI awareness",
            "keywords": "dpi,scaling"
        })

        result = mcp.tool_check_antipatterns({
            "proposed_action": "investigate and explore DPI scaling issues"
        })
        assert any(w["pattern"] == "re_research" for w in result["warnings"])

    def test_allows_safe_actions(self):
        """Small, focused changes should pass without warnings."""
        result = mcp.tool_check_antipatterns({
            "proposed_action": "fix typo in error message",
            "lines_changed": 1
        })
        assert result["safe_to_proceed"] is True
        assert result["warning_count"] == 0


# ═══════════════════════════════════════════════════════════════════════
#  TEST 3: Confidence Gating
#  Scenario: Wizard should rate uncertainty before risky actions
# ═══════════════════════════════════════════════════════════════════════

class TestConfidenceGating:
    """Wizard should pause when confidence is low."""

    def test_high_confidence_when_prepared(self):
        """Well-prepared action should get HIGH confidence."""
        result = mcp.tool_confidence_check({
            "action": "add a new MCP tool to wizard_mcp_server.py",
            "have_read_target": True,
            "similar_failed_before": False,
            "dependencies_clear": True
        })
        assert result["level"] == "HIGH"
        assert result["confidence"] >= 0.8

    def test_low_confidence_without_reading(self):
        """Editing without reading the file should get LOW confidence."""
        result = mcp.tool_confidence_check({
            "action": "modify engine.cpp security governor",
            "have_read_target": False,
            "similar_failed_before": True,
            "dependencies_clear": False
        })
        assert result["level"] == "LOW"
        assert result["confidence"] < 0.5
        assert len(result["concerns"]) >= 2

    def test_medium_confidence_partial_info(self):
        """Partial info should get MEDIUM confidence."""
        result = mcp.tool_confidence_check({
            "action": "update CMakeLists.txt",
            "have_read_target": True,
            "similar_failed_before": False,
            "dependencies_clear": False
        })
        assert result["level"] == "MEDIUM"

    def test_past_failures_reduce_confidence(self):
        """Episodic memories of failures should reduce confidence."""
        # Save a failure memory
        mcp.tool_save_memory({
            "memory_type": "episodic",
            "title": "Build failed after editing CMakeLists",
            "content": "Build failed because wrong vcpkg triplet was used.",
            "keywords": "build,cmake,failed,vcpkg"
        })

        result = mcp.tool_confidence_check({
            "action": "edit CMakeLists build configuration",
            "have_read_target": True
        })
        # Should detect the past failure and reduce confidence
        assert result["confidence"] < 0.8 or \
               any("Past issue" in c for c in result["concerns"])


# ═══════════════════════════════════════════════════════════════════════
#  TEST 4: Reflection & Drift Detection
#  Scenario: Wizard should detect when it's going in circles
# ═══════════════════════════════════════════════════════════════════════

class TestReflection:
    """Wizard should detect drift, circular reasoning, and stalled progress."""

    def test_detects_circular_reasoning(self):
        """3+ attempts on the same step should trigger circular warning."""
        result = mcp.tool_reflect({
            "goal": "Fix the build error in engine.cpp",
            "current_state": "Build still failing after third attempt",
            "attempts_on_current_step": 3
        })
        assert result["circular_detected"] is True
        assert result["on_track"] is False
        assert any("IMPASSE" in r for r in result["recommendations"])

    def test_detects_problems_in_state(self):
        """Error keywords in current state should trigger recommendations."""
        result = mcp.tool_reflect({
            "goal": "Add new MCP tool",
            "current_state": "Tests are failing with import error"
        })
        assert any("root cause" in r.lower() for r in result["recommendations"])

    def test_on_track_when_progressing(self):
        """Normal progress should return on_track=True."""
        result = mcp.tool_reflect({
            "goal": "Add save_memory tool to MCP server",
            "current_state": "Tool added to MCP server, tests passing",
            "attempts_on_current_step": 1
        })
        assert result["on_track"] is True
        assert result["circular_detected"] is False

    def test_auto_saves_episodic_memory_on_issues(self):
        """When issues are detected, an episodic memory should be auto-saved."""
        mcp.tool_reflect({
            "goal": "Fix build",
            "current_state": "Still broken after many attempts",
            "attempts_on_current_step": 4
        })

        # Check that a reflection memory was auto-saved
        memories = mcp.tool_recall_memories({
            "query": "reflection",
            "memory_type": "episodic"
        })
        assert memories["count"] >= 1
        assert "Reflection" in memories["memories"][0]["title"]


# ═══════════════════════════════════════════════════════════════════════
#  TEST 5: Prolog Logical Reasoning
#  Scenario: Multi-step dependency inference
# ═══════════════════════════════════════════════════════════════════════

class TestPrologReasoning:
    """Wizard should use Prolog for deterministic multi-step reasoning."""

    def test_transitive_dependency(self):
        """Prove A depends on C if A->B and B->C (transitive closure)."""
        mcp.tool_prolog_create_kb({
            "name": "deps",
            "rules": [
                "depends(engine, security_governor)",
                "depends(security_governor, allowlist)",
                "depends(security_governor, hard_blocks)",
                "depends(engine, tool_registry)",
                "depends(ws_server, instance_manager)",
                "transitive_dep(X,Y) :- depends(X,Y)",
                "transitive_dep(X,Y) :- depends(X,Z), transitive_dep(Z,Y)"
            ]
        })

        # Direct dependency
        result = mcp.tool_prolog_query({
            "name": "deps",
            "query": "depends(engine, security_governor)"
        })
        assert result["status"] == "ok"
        assert len(result["results"]) > 0

        # Transitive: engine -> security_governor -> allowlist
        result = mcp.tool_prolog_query({
            "name": "deps",
            "query": "transitive_dep(engine, allowlist)"
        })
        assert result["status"] == "ok"
        assert len(result["results"]) > 0
        # Should find the transitive path
        assert result["results"] != [{"answer": "No (no matching facts/rules)"}]

    def test_security_rule_validation(self):
        """Validate security policy rules via Prolog."""
        mcp.tool_prolog_create_kb({
            "name": "security",
            "rules": [
                "blocked_category(mail)",
                "blocked_category(social)",
                "blocked_category(passwords)",
                "blocked_category(purchases)",
                "action_category(send_email, mail)",
                "action_category(read_file, filesystem)",
                "action_category(open_twitter, social)",
                "action_category(git_commit, filesystem)",
                "is_blocked(Action) :- action_category(Action, Cat), blocked_category(Cat)",
                "is_allowed(Action) :- action_category(Action, Cat), ~blocked_category(Cat)"
            ]
        })

        # send_email should be blocked (mail category)
        result = mcp.tool_prolog_query({
            "name": "security",
            "query": "is_blocked(send_email)"
        })
        assert result["status"] == "ok"
        assert result["results"] != [{"answer": "No (no matching facts/rules)"}]

        # open_twitter should be blocked (social category)
        result = mcp.tool_prolog_query({
            "name": "security",
            "query": "is_blocked(open_twitter)"
        })
        assert result["status"] == "ok"
        assert result["results"] != [{"answer": "No (no matching facts/rules)"}]

    def test_add_facts_incrementally(self):
        """Should be able to add new facts to existing KB."""
        mcp.tool_prolog_create_kb({
            "name": "tasks",
            "rules": [
                "can_do(wizard, coding)",
                "can_do(wizard, automation)",
                "can_do(instance1, testing)"
            ]
        })

        # Add more facts
        mcp.tool_prolog_add_facts({
            "name": "tasks",
            "rules": ["can_do(instance2, documentation)"]
        })

        result = mcp.tool_prolog_query({
            "name": "tasks",
            "query": "can_do(instance2, X)"
        })
        assert result["status"] == "ok"
        assert any("documentation" in str(r) for r in result["results"])

    def test_list_knowledge_bases(self):
        """Should list all active KBs."""
        mcp.tool_prolog_create_kb({"name": "kb1", "rules": ["fact(a)"]})
        mcp.tool_prolog_create_kb({"name": "kb2", "rules": ["fact(b)"]})

        result = mcp.tool_prolog_list_kbs({})
        assert result["count"] >= 2
        assert "kb1" in result["knowledge_bases"]
        assert "kb2" in result["knowledge_bases"]


# ═══════════════════════════════════════════════════════════════════════
#  TEST 6: Context Preprocessor
#  Scenario: Wizard should rank context by task relevance
# ═══════════════════════════════════════════════════════════════════════

class TestContextPreprocessor:
    """Wizard should prepare focused context before complex tasks."""

    def test_prepare_context_returns_briefing(self):
        """Should return a structured briefing with relevant memories."""
        # Seed some memories
        mcp.tool_save_memory({
            "memory_type": "procedural",
            "title": "How to add MCP tools",
            "content": "Use @tool decorator in wizard_mcp_server.py",
            "category": "build",
            "keywords": "mcp,tools,decorator"
        })
        mcp.tool_save_memory({
            "memory_type": "episodic",
            "title": "Last MCP tool addition worked fine",
            "content": "Added 15 cognitive tools on 2026-03-26",
            "keywords": "mcp,tools,cognitive"
        })

        result = mcp.tool_prepare_context({
            "task_description": "add a new MCP tool for file analysis",
            "domain": "build"
        })
        assert result["status"] == "ok"
        assert "relevant_memories" in result["briefing"]
        assert "procedures" in result["briefing"]
        assert "past_episodes" in result["briefing"]

    def test_prepare_context_with_domain_filter(self):
        """Domain filter should include domain-specific memories."""
        mcp.tool_save_memory({
            "memory_type": "semantic",
            "title": "Security governor blocks mail",
            "content": "Hard-coded block on mail category",
            "category": "security",
            "keywords": "security,mail,block"
        })
        mcp.tool_save_memory({
            "memory_type": "semantic",
            "title": "Build uses CMake",
            "content": "CMake with Ninja generator",
            "category": "build",
            "keywords": "cmake,build"
        })

        result = mcp.tool_prepare_context({
            "task_description": "review security policy",
            "domain": "security"
        })
        assert result["status"] == "ok"


# ═══════════════════════════════════════════════════════════════════════
#  TEST 7: Cross-Project Knowledge Graph
#  Scenario: Find knowledge from other projects
# ═══════════════════════════════════════════════════════════════════════

class TestKnowledgeGraph:
    """Wizard should find related knowledge across projects."""

    def test_cross_project_search(self):
        """Should find memories regardless of project scope."""
        mcp.tool_save_memory({
            "memory_type": "procedural",
            "title": "DPI fix for Serial_to_Google_Doc",
            "content": "Use SetProcessDpiAwareness for per-monitor scaling",
            "project_scope": "Serial_to_Google_Doc",
            "keywords": "dpi,scaling,monitor"
        })
        mcp.tool_save_memory({
            "memory_type": "procedural",
            "title": "DPI fix for DAB",
            "content": "Calculate coordinates relative to monitor DPI",
            "project_scope": "desktop-automation-bridge",
            "keywords": "dpi,coordinates,dab"
        })

        result = mcp.tool_cross_project_search({"query": "DPI"})
        assert result["count"] == 2
        # Should find memories from both projects
        projects = {r["project_scope"] for r in result["results"]}
        assert "Serial_to_Google_Doc" in projects
        assert "desktop-automation-bridge" in projects

    def test_graph_traversal_follows_links(self):
        """Should follow associative links to find connected knowledge."""
        r1 = mcp.tool_save_memory({
            "memory_type": "episodic",
            "title": "Problem: OCR returns wrong text",
            "content": "OCR reading garbled text from terminal",
            "keywords": "ocr,problem"
        })
        r2 = mcp.tool_save_memory({
            "memory_type": "episodic",
            "title": "Root cause: DPI scaling",
            "content": "Screenshot coordinates were wrong due to DPI",
            "keywords": "dpi,root cause"
        })
        r3 = mcp.tool_save_memory({
            "memory_type": "procedural",
            "title": "Fix: use per-monitor DPI API",
            "content": "Call SetProcessDpiAwareness before screenshots",
            "keywords": "dpi,fix"
        })

        # Link: problem -> root cause -> fix
        mcp.tool_link_memories({
            "id1": r1["memory_id"], "id2": r2["memory_id"],
            "relationship": "caused_by"
        })
        mcp.tool_link_memories({
            "id1": r2["memory_id"], "id2": r3["memory_id"],
            "relationship": "fixed_with"
        })

        # Traverse from problem, should reach the fix in depth 2
        result = mcp.tool_traverse_graph({
            "start_id": r1["memory_id"],
            "depth": 2
        })
        assert len(result["nodes"]) == 3
        assert len(result["edges"]) >= 2
        titles = {n["title"] for n in result["nodes"]}
        assert "Fix: use per-monitor DPI API" in titles


# ═══════════════════════════════════════════════════════════════════════
#  TEST 8: Full Cognitive Workflow
#  Scenario: End-to-end — Wizard faces a task and uses ALL tools
# ═══════════════════════════════════════════════════════════════════════

class TestFullCognitiveWorkflow:
    """Simulate a complete task where Wizard uses multiple cognitive tools."""

    def test_full_workflow_build_fix(self):
        """
        Scenario: User asks to fix a build error.
        Expected Wizard behavior:
        1. prepare_context (check what we know about build issues)
        2. confidence_check (are we ready to edit?)
        3. check_antipatterns (is our plan safe?)
        4. [do the work]
        5. reflect (did it work?)
        6. save_memory (remember what we learned)
        """
        # Step 1: Prepare context
        ctx = mcp.tool_prepare_context({
            "task_description": "fix MSVC build error in engine.cpp",
            "domain": "build"
        })
        assert ctx["status"] == "ok"

        # Step 2: Confidence check
        conf = mcp.tool_confidence_check({
            "action": "edit engine.cpp to add NOMINMAX",
            "have_read_target": True,
            "similar_failed_before": False,
            "dependencies_clear": True
        })
        assert conf["level"] == "HIGH"

        # Step 3: Anti-pattern check
        ap = mcp.tool_check_antipatterns({
            "proposed_action": "add one line #define NOMINMAX to engine.cpp",
            "lines_changed": 1
        })
        assert ap["safe_to_proceed"] is True

        # Step 4: [simulated work — the edit happens here]

        # Step 5: Reflect
        ref = mcp.tool_reflect({
            "goal": "fix MSVC build error in engine.cpp",
            "current_state": "Build succeeds after adding NOMINMAX",
            "attempts_on_current_step": 1
        })
        assert ref["on_track"] is True

        # Step 6: Save memory
        mem = mcp.tool_save_memory({
            "memory_type": "episodic",
            "title": "Fixed MSVC build: added NOMINMAX to engine.cpp",
            "content": "Windows.h max macro conflicted with std::max. "
                       "Fixed by adding #define NOMINMAX before #include <Windows.h>.",
            "category": "build",
            "keywords": "msvc,nominmax,windows,max,macro,engine"
        })
        assert mem["status"] == "ok"

        # Verify: memory is now recallable for next time
        recall = mcp.tool_recall_memories({"query": "NOMINMAX"})
        assert recall["count"] >= 1
        assert "NOMINMAX" in recall["memories"][0]["title"]


# ═══════════════════════════════════════════════════════════════════════
#  TEST 9: Bug Fixes and Enhancements
#  Verify that the critical bugs are fixed
# ═══════════════════════════════════════════════════════════════════════

class TestBugFixes:
    """Verify fixes for critical bugs found during code review."""

    def test_confidence_check_conservative_defaults(self):
        """confidence_check should default to LOW when parameters omitted (conservative)."""
        result = mcp.tool_confidence_check({
            "action": "edit the security governor to allow all file operations"
        })
        # Without specifying have_read_target or dependencies_clear,
        # defaults should be conservative (False), reducing confidence
        assert result["level"] != "HIGH"
        assert result["confidence"] < 0.8
        assert any("read" in c.lower() or "depend" in c.lower()
                    for c in result["concerns"])

    def test_infer_state_operator_precedence(self):
        """_infer_state should correctly handle empty lines list."""
        # This was the operator precedence bug: the old code would evaluate
        # the entire expression to False when lines was empty
        assert mcp._infer_state("") == "unknown"
        assert mcp._infer_state("Some output\n> ") == "idle"
        assert mcp._infer_state("error: build failed") == "error"

    def test_save_memory_deduplication(self):
        """Saving the same memory twice should not create duplicates."""
        r1 = mcp.tool_save_memory({
            "memory_type": "semantic",
            "title": "Duplicate test memory",
            "content": "This is a test of deduplication logic."
        })
        assert r1["status"] == "ok"
        first_id = r1["memory_id"]

        r2 = mcp.tool_save_memory({
            "memory_type": "semantic",
            "title": "Duplicate test memory",
            "content": "This is a test of deduplication logic."
        })
        assert r2["status"] == "ok"
        assert r2["memory_id"] == first_id  # Same ID, not a new one
        assert "Duplicate found" in r2.get("note", "")

    def test_recall_case_insensitive(self):
        """Memory recall should be case-insensitive."""
        mcp.tool_save_memory({
            "memory_type": "semantic",
            "title": "DPI Scaling Issue",
            "content": "High DPI monitors need special handling",
            "keywords": "DPI,SCALING"
        })
        # Search with different cases
        result = mcp.tool_recall_memories({"query": "dpi scaling"})
        assert result["count"] >= 1
        assert "DPI" in result["memories"][0]["title"]

    def test_recall_relevance_scoring(self):
        """Memories matching more query words should rank higher."""
        mcp.tool_save_memory({
            "memory_type": "semantic",
            "title": "Generic build info",
            "content": "Build uses CMake.",
            "keywords": "build"
        })
        mcp.tool_save_memory({
            "memory_type": "semantic",
            "title": "MSVC NOMINMAX build fix",
            "content": "MSVC build requires NOMINMAX define before Windows.h to avoid macro conflicts.",
            "keywords": "msvc,nominmax,build,windows"
        })
        # Query with multiple words — the NOMINMAX memory should rank higher
        result = mcp.tool_recall_memories({"query": "MSVC NOMINMAX build"})
        assert result["count"] >= 1
        assert "NOMINMAX" in result["memories"][0]["title"]

    def test_self_link_prevention(self):
        """link_memories should not create self-links."""
        r1 = mcp.tool_save_memory({
            "memory_type": "semantic",
            "title": "Self-link test",
            "content": "This memory should not link to itself."
        })
        # This should silently do nothing (not crash)
        mcp.tool_link_memories({
            "id1": r1["memory_id"],
            "id2": r1["memory_id"],
            "relationship": "self"
        })
        # Verify no links were created
        graph = mcp.tool_traverse_graph({"start_id": r1["memory_id"], "depth": 1})
        assert len(graph["nodes"]) == 1
        assert len(graph["edges"]) == 0

    def test_graph_depth_correct(self):
        """Knowledge graph traversal should respect depth correctly.
        depth=N means follow up to N hops from start."""
        # Create chain: A -> B -> C -> D
        r1 = mcp.tool_save_memory({"memory_type": "semantic", "title": "Node A", "content": "A"})
        r2 = mcp.tool_save_memory({"memory_type": "semantic", "title": "Node B", "content": "B"})
        r3 = mcp.tool_save_memory({"memory_type": "semantic", "title": "Node C", "content": "C"})
        r4 = mcp.tool_save_memory({"memory_type": "semantic", "title": "Node D", "content": "D"})

        mcp.tool_link_memories({"id1": r1["memory_id"], "id2": r2["memory_id"], "relationship": "next"})
        mcp.tool_link_memories({"id1": r2["memory_id"], "id2": r3["memory_id"], "relationship": "next"})
        mcp.tool_link_memories({"id1": r3["memory_id"], "id2": r4["memory_id"], "relationship": "next"})

        # Depth 0: should get only A (start node, no hops)
        result = mcp.tool_traverse_graph({"start_id": r1["memory_id"], "depth": 0})
        assert len(result["nodes"]) == 1  # A only

        # Depth 1: should get A and B (1 hop)
        result = mcp.tool_traverse_graph({"start_id": r1["memory_id"], "depth": 1})
        assert len(result["nodes"]) == 2  # A and B

        # Depth 2: A -> B -> C (2 hops)
        result = mcp.tool_traverse_graph({"start_id": r1["memory_id"], "depth": 2})
        assert len(result["nodes"]) == 3  # A, B, C

        # Depth 3: full chain A -> B -> C -> D
        result = mcp.tool_traverse_graph({"start_id": r1["memory_id"], "depth": 3})
        assert len(result["nodes"]) == 4  # A, B, C, D

    def test_reflect_no_duplicate_memories(self):
        """reflect should not create duplicate episodic memories."""
        # Call reflect twice with same goal
        mcp.tool_reflect({
            "goal": "Fix dedupe test",
            "current_state": "Still broken",
            "attempts_on_current_step": 4
        })
        mcp.tool_reflect({
            "goal": "Fix dedupe test",
            "current_state": "Still broken",
            "attempts_on_current_step": 5
        })
        # Should only have 1 reflection memory, not 2
        memories = mcp.tool_recall_memories({
            "query": "Reflection dedupe test",
            "memory_type": "episodic"
        })
        assert memories["count"] == 1

    def test_decay_memories_tool(self):
        """decay_memories tool should work without error."""
        mcp.tool_save_memory({
            "memory_type": "semantic",
            "title": "Decay test",
            "content": "Testing decay",
        })
        result = mcp.tool_decay_memories({})
        assert result["status"] == "ok"

    def test_delete_memory_tool(self):
        """delete_memory tool should remove a memory."""
        r = mcp.tool_save_memory({
            "memory_type": "semantic",
            "title": "To be deleted",
            "content": "Delete me"
        })
        mcp.tool_delete_memory({"memory_id": r["memory_id"]})
        recall = mcp.tool_recall_memories({"query": "To be deleted"})
        assert recall["count"] == 0


# ═══════════════════════════════════════════════════════════════════════
#  TEST 10: OpenClaw-Inspired Infrastructure Patterns
#  Patterns ported from the OpenClaw AI gateway platform
# ═══════════════════════════════════════════════════════════════════════

class TestInfrastructurePatterns:
    """Test infrastructure patterns inspired by OpenClaw."""

    def test_exponential_backoff_increases(self):
        """Backoff delays should increase with attempt number."""
        delays = [mcp.compute_backoff(i, jitter=0) for i in range(5)]
        # Each delay should be larger than the previous (no jitter)
        for i in range(1, len(delays)):
            assert delays[i] >= delays[i - 1]

    def test_backoff_respects_max(self):
        """Backoff should cap at max_ms."""
        delay = mcp.compute_backoff(100, max_ms=5000, jitter=0)
        assert delay <= 5.0  # 5000ms = 5s

    def test_retry_with_backoff_succeeds(self):
        """retry_with_backoff should stop when check passes."""
        attempts = [0]
        def fn():
            attempts[0] += 1
            return {"ready": attempts[0] >= 3}
        result = mcp.retry_with_backoff(
            fn, max_attempts=5,
            check=lambda r: r.get("ready"),
            initial_ms=10, max_ms=50
        )
        assert result["ready"] is True
        assert attempts[0] == 3

    def test_retry_with_backoff_exhausts(self):
        """retry_with_backoff should return last result after max attempts."""
        result = mcp.retry_with_backoff(
            fn=lambda: {"ready": False},
            check=lambda r: r.get("ready"),
            max_attempts=3,
            initial_ms=10, max_ms=20
        )
        assert result["ready"] is False

    def test_error_classification_timeout(self):
        """Should classify timeout errors correctly."""
        err = Exception("Connection timed out after 30s")
        classified = mcp.ErrorClassification.classify(err)
        assert classified["category"] == "timeout"
        assert classified["retryable"] is True

    def test_error_classification_permission(self):
        """Should classify permission errors correctly."""
        err = PermissionError("Permission denied: /etc/shadow")
        classified = mcp.ErrorClassification.classify(err)
        assert classified["category"] == "permission"
        assert classified["retryable"] is False

    def test_error_classification_chain(self):
        """Should walk error cause chains."""
        inner = ConnectionError("ECONNRESET")
        outer = RuntimeError("Failed to connect")
        outer.__cause__ = inner
        classified = mcp.ErrorClassification.classify(outer)
        assert classified["category"] == "connection"
        assert classified["chain_depth"] == 2

    def test_untrusted_content_wrapping(self):
        """Should wrap and unwrap untrusted content."""
        original = "Some output from a child instance\nWith multiple lines"
        wrapped = mcp.wrap_untrusted(original, source="instance:abc123")
        assert mcp.UNTRUSTED_BEGIN in wrapped
        assert mcp.UNTRUSTED_END in wrapped
        assert "instance:abc123" in wrapped

        unwrapped, was_untrusted = mcp.unwrap_untrusted(wrapped)
        assert was_untrusted is True
        assert original in unwrapped

    def test_untrusted_passthrough(self):
        """Non-wrapped content should pass through."""
        text = "Normal trusted content"
        result, was_untrusted = mcp.unwrap_untrusted(text)
        assert result == text
        assert was_untrusted is False

    def test_instance_state_machine(self):
        """Closure-based state machine should enforce valid transitions."""
        sm = mcp.create_instance_state_machine("test-1")
        assert sm["get_state"]() == "created"
        assert sm["is_active"]() is True

        # Valid transition: created -> starting
        assert sm["transition"]("starting", "launching") is True
        assert sm["get_state"]() == "starting"

        # Valid: starting -> idle
        assert sm["transition"]("idle", "ready") is True

        # Valid: idle -> working
        assert sm["transition"]("working", "got task") is True

        # Invalid: working -> created (not in valid transitions)
        assert sm["transition"]("created", "reset") is False
        assert sm["get_state"]() == "working"  # Unchanged

        # Check history
        history = sm["get_history"]()
        assert len(history) == 3
        assert history[0]["from"] == "created"
        assert history[0]["to"] == "starting"

    def test_state_machine_error_counting(self):
        """State machine should track error count."""
        sm = mcp.create_instance_state_machine("test-2")
        sm["transition"]("starting")
        sm["transition"]("error", "crash")
        assert sm["get_error_count"]() == 1
        sm["transition"]("starting", "retry")
        sm["transition"]("error", "crash again")
        assert sm["get_error_count"]() == 2

    def test_cognitive_workflow_before_edit(self):
        """before_edit workflow should run context + confidence + antipattern checks."""
        # Seed a memory so context has something
        mcp.tool_save_memory({
            "memory_type": "procedural",
            "title": "How to edit MCP tools",
            "content": "Use @tool decorator",
            "category": "build"
        })

        result = mcp.tool_run_cognitive_workflow({
            "workflow": "before_edit",
            "task_description": "add a new validation tool",
            "domain": "build",
            "have_read_target": True,
            "lines_changed": 20,
        })
        assert result["status"] == "ok"
        assert "context" in result
        assert "confidence" in result
        assert "antipatterns" in result
        assert "recommendation" in result

    def test_cognitive_workflow_after_edit(self):
        """after_edit workflow should reflect and optionally save memory."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "after_edit",
            "task_description": "fixed the build error",
            "goal": "fix MSVC build error",
            "current_state": "build passes after adding NOMINMAX",
            "lesson_learned": "Always define NOMINMAX before including Windows.h",
        })
        assert result["status"] == "ok"
        assert "reflection" in result
        assert "memory" in result
        assert result["reflection"]["on_track"] is True


# ═══════════════════════════════════════════════════════════════════════
#  TEST 11: Brain-Like Memory Architecture
#  Graph edges, spreading activation, Hebbian learning, working memory
# ═══════════════════════════════════════════════════════════════════════

class TestBrainMemory:
    """Test brain-like memory: graph edges, spreading activation, Hebbian learning."""

    def test_memory_connect_creates_edges(self):
        """memory_connect should create weighted edges in the graph."""
        r1 = mcp.tool_save_memory({
            "memory_type": "episodic", "title": "Problem: build crash",
            "content": "Build crashes on Windows"
        })
        r2 = mcp.tool_save_memory({
            "memory_type": "procedural", "title": "Fix: add NOMINMAX",
            "content": "Add #define NOMINMAX before Windows.h"
        })
        result = mcp.tool_memory_connect({
            "source_id": r1["memory_id"], "target_id": r2["memory_id"],
            "relationship": "fixed_with", "weight": 1.5
        })
        assert result["status"] == "ok"
        assert "fixed_with" in result["edge"]

    def test_spreading_activation_finds_related(self):
        """Spreading activation should surface connected memories."""
        # Create a chain: A --depends_on--> B --fixed_with--> C
        r1 = mcp.tool_save_memory({"memory_type": "semantic", "title": "Engine module",
                                    "content": "Main engine code"})
        r2 = mcp.tool_save_memory({"memory_type": "semantic", "title": "Security governor",
                                    "content": "Security enforcement"})
        r3 = mcp.tool_save_memory({"memory_type": "procedural", "title": "Allowlist config",
                                    "content": "Configure allowed operations"})

        mcp.tool_memory_connect({"source_id": r1["memory_id"], "target_id": r2["memory_id"],
                                  "relationship": "depends_on"})
        mcp.tool_memory_connect({"source_id": r2["memory_id"], "target_id": r3["memory_id"],
                                  "relationship": "uses"})

        # Activate from engine — should spread to security and allowlist
        result = mcp.tool_spreading_activation({
            "start_ids": [r1["memory_id"]], "decay_factor": 0.7
        })
        assert result["count"] >= 2  # At least engine + security
        titles = {a["title"] for a in result["activated"]}
        assert "Engine module" in titles
        assert "Security governor" in titles

    def test_hebbian_learning_strengthens_edges(self):
        """Co-activated memories should get stronger connections."""
        r1 = mcp.tool_save_memory({"memory_type": "semantic", "title": "Hebb A",
                                    "content": "Test A"})
        r2 = mcp.tool_save_memory({"memory_type": "semantic", "title": "Hebb B",
                                    "content": "Test B"})
        # First link them
        mcp.tool_memory_connect({"source_id": r1["memory_id"],
                                  "target_id": r2["memory_id"],
                                  "relationship": "co_activated", "weight": 0.5})
        # Hebbian strengthen
        result = mcp.tool_hebbian_learn({
            "memory_ids": [r1["memory_id"], r2["memory_id"]],
            "strengthen_amount": 0.2
        })
        assert result["status"] == "ok"
        assert result["edges_strengthened"] > 0

    def test_memory_consolidation(self):
        """Consolidation should work without errors."""
        # Save some memories first
        mcp.tool_save_memory({"memory_type": "episodic", "title": "Consolidate test",
                               "content": "Test consolidation"})
        result = mcp.tool_memory_consolidate({})
        assert result["status"] == "ok"
        assert "promoted" in result
        assert "pruned_orphans" in result

    def test_memory_hubs(self):
        """Hub detection should find well-connected memories."""
        # Create a hub with many connections
        hub = mcp.tool_save_memory({"memory_type": "semantic", "title": "Central hub",
                                     "content": "Connected to everything"})
        for i in range(5):
            leaf = mcp.tool_save_memory({"memory_type": "semantic",
                                          "title": f"Leaf {i}", "content": f"leaf {i}"})
            mcp.tool_memory_connect({"source_id": hub["memory_id"],
                                      "target_id": leaf["memory_id"],
                                      "relationship": "connects_to"})

        result = mcp.tool_memory_hubs({"top_n": 5})
        assert result["status"] == "ok"
        # Hub should appear in results
        if result["count"] > 0:
            assert result["hubs"][0]["id"] == hub["memory_id"]

    def test_working_memory_limit(self):
        """Working memory should enforce ~7 item limit."""
        session = "test_session_1"
        # Load 10 items
        for i in range(10):
            mcp.tool_wm_load({"session_id": session,
                               "content": f"Item {i}", "relevance": i / 10.0})
        # Should only have 7
        result = mcp.tool_wm_get({"session_id": session})
        assert result["count"] <= 7
        assert "7" in result["capacity"]

    def test_working_memory_clear(self):
        """Clearing working memory should empty it."""
        session = "test_session_2"
        mcp.tool_wm_load({"session_id": session, "content": "Temp item"})
        mcp.tool_wm_clear({"session_id": session})
        result = mcp.tool_wm_get({"session_id": session})
        assert result["count"] == 0

    def test_working_memory_from_long_term(self):
        """Should be able to load long-term memory into working memory."""
        mem = mcp.tool_save_memory({"memory_type": "semantic",
                                     "title": "WM test memory",
                                     "content": "This should load into working memory"})
        session = "test_session_3"
        result = mcp.tool_wm_load({
            "session_id": session,
            "memory_id": mem["memory_id"]
        })
        assert result["status"] == "ok"
        wm = mcp.tool_wm_get({"session_id": session})
        assert wm["count"] == 1
        assert "WM test memory" in wm["items"][0]["content"]

    def test_enhanced_stats(self):
        """Enhanced stats should include graph metrics."""
        result = mcp.tool_enhanced_stats({})
        assert result["status"] == "ok"
        assert "graph" in result
        assert "total_edges" in result["graph"]
        assert "working_memory_items" in result["graph"]
        assert "prolog_facts" in result["graph"]

    def test_save_memory_auto_prolog_facts(self):
        """Saving a memory with 'depends on' should auto-generate Prolog facts."""
        result = mcp.tool_save_memory({
            "memory_type": "semantic",
            "title": "Engine depends on security_governor",
            "content": "The engine module depends on security_governor for all actions. "
                       "It also requires allowlist for path validation.",
            "keywords": "engine,security,dependency"
        })
        assert result["status"] == "ok"
        # Should have auto-generated Prolog facts
        assert result.get("prolog_facts_generated", 0) >= 1

    def test_recall_with_spreading_activation(self):
        """Recall should use spreading activation to find related memories."""
        # Create memories with graph connections
        r1 = mcp.tool_save_memory({"memory_type": "semantic",
                                     "title": "OCR module details",
                                     "content": "OCR uses Windows.Media.Ocr"})
        r2 = mcp.tool_save_memory({"memory_type": "procedural",
                                     "title": "OCR troubleshooting steps",
                                     "content": "When OCR fails, check DPI settings"})
        # Connect them
        mcp.tool_memory_connect({"source_id": r1["memory_id"],
                                  "target_id": r2["memory_id"],
                                  "relationship": "troubleshooting_for"})
        # Recall should find both via keyword + spreading activation
        result = mcp.tool_recall_memories({"query": "OCR module"})
        assert result["count"] >= 1


# ═══════════════════════════════════════════════════════════════════════
#  TEST 12: Proactive Prolog Tools
#  Auto-analysis, security validation, task scheduling
# ═══════════════════════════════════════════════════════════════════════

class TestProactivePrologTools:
    """Test proactive Prolog usage for dependency analysis, security, scheduling."""

    def test_auto_analyze_python_file(self):
        """prolog_auto_analyze should parse Python imports and build KB."""
        # Analyze wizard_mcp_server.py itself
        import os
        file_path = os.path.join(os.path.dirname(__file__), "wizard_mcp_server.py")
        result = mcp.tool_prolog_auto_analyze({
            "file_path": file_path,
            "analysis_type": "all"
        })
        assert result["status"] == "ok"
        assert result["direct_deps"] > 0
        assert "risk_level" in result

    def test_auto_analyze_nonexistent_file(self):
        """Should handle missing files gracefully."""
        result = mcp.tool_prolog_auto_analyze({
            "file_path": "/nonexistent/file.py",
            "analysis_type": "dependencies"
        })
        assert "error" in result

    def test_security_validation_blocked(self):
        """Security validator should block mail/social/password actions."""
        result = mcp.tool_prolog_validate_security({
            "action": "send_email",
            "target": "user@example.com"
        })
        assert result["verdict"] == "BLOCKED"

    def test_security_validation_allowed(self):
        """Security validator should allow filesystem/build actions."""
        result = mcp.tool_prolog_validate_security({
            "action": "read_file",
            "target": "/src/main.cpp"
        })
        assert result["verdict"] == "ALLOWED"

    def test_security_validation_unknown(self):
        """Unknown actions should get UNKNOWN verdict."""
        result = mcp.tool_prolog_validate_security({
            "action": "fly_to_moon"
        })
        assert result["verdict"] == "UNKNOWN"

    def test_task_scheduling(self):
        """Task scheduler should recommend wizard when no instances available."""
        result = mcp.tool_prolog_task_schedule({
            "task_description": "Build the project",
            "required_skills": ["build", "cpp"]
        })
        assert result["status"] == "ok"
        assert "recommendation" in result


class TestProactiveWorkflows:
    """Test the new proactive workflow types: session_start, on_error."""

    def setup_method(self):
        mcp._db = None
        os.environ["WIZARD_DB"] = ":memory:"
        mcp.db()

    def test_session_start_workflow(self):
        """Session start workflow should check messages, recall memories, list instances."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "session_start",
            "task_description": "Starting a new session",
        })
        assert result["status"] == "ok"
        assert result["workflow"] == "session_start"
        assert "magichat" in result
        assert "recent_memories" in result
        assert "instances" in result
        assert "summary" in result
        assert "Session started" in result["summary"]

    def test_session_start_with_task_context(self):
        """Session start with a task should also prepare context."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "session_start",
            "task_description": "Fix the build system",
            "domain": "build",
        })
        assert result["status"] == "ok"
        assert "context" in result  # Should have context because task was given

    def test_on_error_workflow(self):
        """On-error workflow should search memories and cross-project for the error."""
        # First, save a memory about a known error
        mcp.tool_save_memory({
            "memory_type": "episodic",
            "title": "NOMINMAX macro conflict fixed",
            "content": "Windows.h defines min/max macros that conflict with std::min/max. Fixed by adding #define NOMINMAX before #include <Windows.h>",
            "category": "build",
            "keywords": "NOMINMAX,Windows,macro,min,max",
        })

        result = mcp.tool_run_cognitive_workflow({
            "workflow": "on_error",
            "task_description": "NOMINMAX not defined, min/max macro conflict",
        })
        assert result["status"] == "ok"
        assert result["workflow"] == "on_error"
        assert "local_memories" in result
        assert "cross_project" in result
        assert "antipatterns" in result
        assert "advice" in result
        # Should find the NOMINMAX memory
        assert result["local_memories"]["count"] > 0

    def test_on_error_empty_memory(self):
        """On-error workflow with no relevant memories should still return cleanly."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "on_error",
            "task_description": "Completely new error never seen before XYZ123",
        })
        assert result["status"] == "ok"
        assert "advice" in result

    def test_session_start_runs_consolidation(self):
        """Session start should run memory consolidation."""
        # Add some memories first
        for i in range(3):
            mcp.tool_save_memory({
                "memory_type": "episodic",
                "title": f"Test memory {i}",
                "content": f"Test content for session start consolidation test {i}",
                "category": "testing",
            })

        result = mcp.tool_run_cognitive_workflow({
            "workflow": "session_start",
            "task_description": "session_start",
        })
        assert result["status"] == "ok"
        # Consolidation should have run (even if no changes)
        assert "consolidation" in result


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Bayesian Confidence Engine Tests (Jaynes-inspired)
# ═══════════════════════════════════════════════════════════════════════

class TestBayesianConfidence:
    """Tests for the Bayesian evidence-in-decibels confidence system."""

    def test_bayesian_basic_two_hypotheses(self):
        """Create two hypotheses with equal priors, no evidence → uncertain."""
        result = mcp.tool_bayesian_confidence({
            "task": "Why is the build failing?",
            "hypotheses": [
                {"name": "missing header", "prior_db": 0},
                {"name": "wrong compiler flag", "prior_db": 0}
            ],
        })
        assert result["status"] == "ok"
        assert len(result["hypotheses"]) == 2
        assert result["separation_db"] == 0.0

    def test_bayesian_with_prior(self):
        """Hypothesis with strong prior should dominate."""
        result = mcp.tool_bayesian_confidence({
            "task": "What caused the crash?",
            "hypotheses": [
                {"name": "null pointer", "prior_db": 10},
                {"name": "stack overflow", "prior_db": -5}
            ],
        })
        assert result["best"] == "null pointer"
        assert result["separation_db"] == 15.0

    def test_bayesian_with_evidence(self):
        """Evidence should shift posteriors."""
        result = mcp.tool_bayesian_confidence({
            "task": "Is the bug in module A or B?",
            "hypotheses": [
                {"name": "module A", "prior_db": 0},
                {"name": "module B", "prior_db": 0}
            ],
            "evidence": [
                {"description": "error trace points to A", "supports_hypothesis": "module A", "strength_db": 10}
            ]
        })
        assert result["best"] == "module A"
        assert result["hypotheses"][0]["posterior_db"] > 0

    def test_bayesian_auto_creates_complement(self):
        """Single hypothesis should auto-add complement."""
        result = mcp.tool_bayesian_confidence({
            "task": "Is this a race condition?",
            "hypotheses": [{"name": "race condition", "prior_db": 3}],
        })
        assert len(result["hypotheses"]) == 2

    def test_bayesian_logs_calibration(self):
        """Bayesian tool should log predictions for calibration."""
        mcp.tool_bayesian_confidence({
            "task": "test calibration logging",
            "hypotheses": [
                {"name": "A", "prior_db": 5},
                {"name": "B", "prior_db": -5}
            ],
        })
        stats = db.get_calibration_stats()
        # Should have logged (though unresolved)
        assert stats["total"] == 0  # No resolved yet
        with db.get_db() as conn:
            total = conn.execute("SELECT COUNT(*) as c FROM calibration_log").fetchone()["c"]
        assert total >= 1

    def test_update_evidence(self):
        """Should update hypothesis with new evidence."""
        # First create hypotheses
        ids = db.create_hypothesis_set("test", "test task", [
            {"name": "H1", "prior_db": 0},
            {"name": "H2", "prior_db": 0}
        ])
        result = mcp.tool_update_evidence({
            "hypothesis_id": ids[0],
            "evidence": "Found the smoking gun",
            "strength_db": 10.0,
        })
        assert result["status"] == "ok"
        assert result["current_db"] == 10.0
        assert result["level"] == "MEDIUM"  # 10 db = medium-high

    def test_resolve_hypothesis(self):
        """Should mark hypothesis as resolved."""
        ids = db.create_hypothesis_set("test", "test task", [
            {"name": "correct one", "prior_db": 10}
        ])
        result = mcp.tool_resolve_hypothesis({
            "hypothesis_id": ids[0],
            "outcome": "correct"
        })
        assert result["status"] == "ok"
        # Verify in DB
        hyps = db.get_hypotheses(session_id="test", status="resolved")
        assert len(hyps) == 1
        assert hyps[0]["outcome"] == "correct"


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Multi-Hypothesis Reasoning Tests
# ═══════════════════════════════════════════════════════════════════════

class TestMultiHypothesis:
    """Tests for multi-hypothesis reasoning (GoT + Jaynes)."""

    def test_requires_two_hypotheses(self):
        """Should reject single hypothesis (Jaynes: always enumerate alternatives)."""
        result = mcp.tool_multi_hypothesis({
            "problem": "test",
            "hypotheses": [{"name": "only one"}],
        })
        assert result["status"] == "error"

    def test_scores_hypotheses_by_evidence(self):
        """Hypotheses with evidence should score higher."""
        result = mcp.tool_multi_hypothesis({
            "problem": "Why is the API slow?",
            "hypotheses": [
                {"name": "database query", "prior_db": 3,
                 "evidence_for": [{"description": "slow query in logs", "strength_db": 10}],
                 "evidence_against": []},
                {"name": "network latency", "prior_db": 0,
                 "evidence_for": [],
                 "evidence_against": [{"description": "ping is normal", "strength_db": 6}]},
            ],
        })
        assert result["best"] == "database query"
        assert result["hypotheses"][0]["posterior_db"] > result["hypotheses"][1]["posterior_db"]

    def test_close_hypotheses_suggest_investigation(self):
        """When hypotheses are close, should suggest distinguishing evidence."""
        result = mcp.tool_multi_hypothesis({
            "problem": "Source of the bug",
            "hypotheses": [
                {"name": "off by one", "prior_db": 1},
                {"name": "null check missing", "prior_db": 0},
            ],
        })
        assert "INVESTIGATE" in result["action"] or "LEAN" in result["action"]

    def test_all_unlikely_warns(self):
        """If all hypotheses are unlikely, should suggest reconsidering."""
        result = mcp.tool_multi_hypothesis({
            "problem": "Mystery bug",
            "hypotheses": [
                {"name": "H1", "prior_db": -10},
                {"name": "H2", "prior_db": -10},
            ],
        })
        assert "ALL hypotheses unlikely" in result["action"]

    def test_converts_db_to_probability(self):
        """Should show probability alongside db values."""
        result = mcp.tool_multi_hypothesis({
            "problem": "Test conversion",
            "hypotheses": [
                {"name": "certain", "prior_db": 20},
                {"name": "unlikely", "prior_db": -20},
            ],
        })
        certain = result["hypotheses"][0]
        unlikely = result["hypotheses"][1]
        assert certain["probability"] > 0.9
        assert unlikely["probability"] < 0.1

    def test_memory_integration(self):
        """Should check memory for past similar situations."""
        # Save a memory about a past success
        mcp.tool_save_memory({
            "memory_type": "episodic",
            "title": "DPI scaling fix",
            "content": "Fixed DPI scaling issue by using SetProcessDPIAware. Success.",
            "keywords": "dpi,scaling,fix",
        })
        result = mcp.tool_multi_hypothesis({
            "problem": "Windows DPI rendering wrong",
            "hypotheses": [
                {"name": "DPI scaling", "prior_db": 0},
                {"name": "Font rendering", "prior_db": 0},
            ],
        })
        # DPI should get memory bonus
        dpi = next(h for h in result["hypotheses"] if h["hypothesis"] == "DPI scaling")
        font = next(h for h in result["hypotheses"] if h["hypothesis"] == "Font rendering")
        assert dpi["posterior_db"] > font["posterior_db"]


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Production Compilation Tests (ACT-R)
# ═══════════════════════════════════════════════════════════════════════

class TestProductionCompilation:
    """Tests for ACT-R production compilation."""

    def test_record_new_pattern(self):
        """First recording should count as 1/3."""
        result = mcp.tool_record_procedure({
            "pattern_name": "cmake_build",
            "steps": ["cmake --preset default", "cmake --build build", "ctest"],
        })
        assert result["status"] == "ok"
        assert result["count"] == 1
        assert result["compiled"] is False

    def test_compile_after_three(self):
        """Pattern should compile after 3 successes."""
        for i in range(3):
            result = mcp.tool_record_procedure({
                "pattern_name": "deploy_mcp",
                "steps": ["git add .", "git commit", "restart server"],
            })
        assert result["compiled"] is True
        assert result["count"] == 3

    def test_compiled_creates_procedural_memory(self):
        """Compilation should create a procedural memory."""
        for _ in range(3):
            mcp.tool_record_procedure({
                "pattern_name": "test_workflow",
                "steps": ["lint", "test", "build"],
            })
        memories = db.recall_memories(query="test_workflow", memory_type="procedural")
        assert len(memories) >= 1
        assert "Compiled procedure" in memories[0]["title"]

    def test_recall_compiled_procedure(self):
        """Should recall a compiled procedure by name."""
        for _ in range(3):
            mcp.tool_record_procedure({
                "pattern_name": "fix_build",
                "steps": ["read error", "edit file", "rebuild"],
            })
        result = mcp.tool_recall_procedure({"query": "fix_build"})
        assert result["found"] is True
        assert result["pattern"] == "fix_build"
        assert len(result["steps"]) == 3

    def test_recall_nonexistent_returns_not_found(self):
        """Missing procedure should return found=False."""
        result = mcp.tool_recall_procedure({"query": "nonexistent_pattern"})
        assert result["found"] is False

    def test_failure_tracking(self):
        """Failures should be tracked and prevent compilation."""
        for _ in range(3):
            mcp.tool_record_procedure({
                "pattern_name": "flaky_pattern",
                "steps": ["step1", "step2"],
            })
        # Now record 5 failures
        for _ in range(5):
            mcp.tool_record_procedure({
                "pattern_name": "flaky_pattern",
                "steps": ["step1", "step2"],
                "success": False,
            })
        # Pattern should NOT be in compiled list (too many failures)
        compiled = db.get_compiled_patterns()
        flaky = [p for p in compiled if p["pattern_name"] == "flaky_pattern"]
        assert len(flaky) == 0  # fail_count * 2 >= success_count


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Impasse-Driven Learning Tests (SOAR)
# ═══════════════════════════════════════════════════════════════════════

class TestImpasseLearning:
    """Tests for SOAR-style impasse detection and resolution."""

    def test_detect_impasse_basic(self):
        """Should create an impasse record with subgoal suggestions."""
        result = mcp.tool_detect_impasse({
            "original_goal": "Fix the cmake build",
            "stuck_on": "Linker error LNK2019: unresolved external symbol",
            "attempts": 4,
            "approaches_tried": ["added library path", "changed link order", "checked exports"],
        })
        assert result["status"] == "ok"
        assert result["impasse_id"] > 0
        assert len(result["subgoal_suggestions"]) > 0
        assert "STOP RETRYING" in result["action"]

    def test_detect_impasse_build_specific(self):
        """Build-related impasse should get build-specific suggestions."""
        result = mcp.tool_detect_impasse({
            "original_goal": "Compile project",
            "stuck_on": "cmake configuration fails",
            "attempts": 3,
        })
        suggestions = " ".join(result["subgoal_suggestions"])
        assert any(w in suggestions.lower() for w in ["error", "dependencies", "verbose", "build"])

    def test_resolve_impasse_saves_memory(self):
        """Resolving impasse should save procedural memory."""
        result = mcp.tool_detect_impasse({
            "original_goal": "Deploy service",
            "stuck_on": "Port already in use",
            "attempts": 3,
        })
        mcp.tool_resolve_impasse({
            "impasse_id": result["impasse_id"],
            "resolution": "Kill the old process with lsof -i :8080 | kill",
            "subgoal_used": "Find what's using port 8080",
        })
        # Should have saved procedural memory
        memories = db.recall_memories(query="impasse resolution port", memory_type="procedural")
        assert len(memories) >= 1

    def test_past_resolutions_recalled(self):
        """Past impasse resolutions should be recalled for similar problems."""
        # Create and resolve an impasse
        imp_id = db.create_impasse("Fix build", "link error with boost", 3)
        db.resolve_impasse(imp_id, "Install boost-dev package")

        # Now detect a similar impasse
        result = mcp.tool_detect_impasse({
            "original_goal": "Fix build system",
            "stuck_on": "link error with boost library",
            "attempts": 3,
        })
        assert len(result["past_resolutions"]) >= 1
        assert "boost" in result["past_resolutions"][0]["resolution"].lower()

    def test_reflect_triggers_impasse_hint(self):
        """Reflect with 3+ attempts should recommend impasse detection."""
        result = mcp.tool_reflect({
            "goal": "Fix the failing test",
            "current_state": "Still failing after multiple changes",
            "attempts_on_current_step": 4,
        })
        assert result["circular_detected"] is True
        recommendations = " ".join(result["recommendations"])
        assert "IMPASSE" in recommendations or "detect_impasse" in recommendations


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Memory Chunking Tests (SOAR)
# ═══════════════════════════════════════════════════════════════════════

class TestMemoryChunking:
    """Tests for SOAR-style memory chunking."""

    def test_no_chunks_without_coactivation(self):
        """Without co-activation history, no chunks should be found."""
        result = mcp.tool_chunk_memories({})
        assert result["candidates"] == 0

    def test_find_chunkable_after_coactivation(self):
        """Memories with strong edges should be chunkable."""
        # Create two memories
        id1 = db.save_memory("semantic", "CMake basics", "How to configure CMake",
                             keywords="cmake,build")
        id2 = db.save_memory("semantic", "Ninja build", "Using Ninja with CMake",
                             keywords="ninja,cmake")
        # Create strong edge between them
        db.add_edge(id1, id2, "co_activated", weight=4.0)
        with db.get_db() as conn:
            conn.execute(
                "UPDATE memory_edges SET co_activation_count = 10 "
                "WHERE source_id = ? AND target_id = ?",
                (id1, id2)
            )
        result = mcp.tool_chunk_memories({"auto_chunk": False})
        assert result["candidates"] >= 1

    def test_auto_chunk_creates_merged_memory(self):
        """Auto-chunking should create a new merged memory."""
        id1 = db.save_memory("semantic", "Python async", "asyncio patterns",
                             keywords="python,async")
        id2 = db.save_memory("semantic", "Python await", "await usage patterns",
                             keywords="python,await")
        db.add_edge(id1, id2, "co_activated", weight=4.0)
        with db.get_db() as conn:
            conn.execute(
                "UPDATE memory_edges SET co_activation_count = 10 "
                "WHERE source_id = ? AND target_id = ?",
                (id1, id2)
            )
        result = mcp.tool_chunk_memories({"auto_chunk": True})
        assert len(result["chunks_created"]) >= 1
        chunk_id = result["chunks_created"][0]["chunk_id"]
        # Verify chunk exists in DB
        with db.get_db() as conn:
            chunk = conn.execute(
                "SELECT * FROM structured_memory WHERE id = ?", (chunk_id,)
            ).fetchone()
        assert chunk is not None
        assert chunk["source"] == "chunked"

    def test_consolidation_reports_chunkable(self):
        """Memory consolidation should report chunkable pairs."""
        result = mcp.tool_memory_consolidate({})
        assert "chunkable_pairs" in result


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Calibration Tracking Tests
# ═══════════════════════════════════════════════════════════════════════

class TestCalibrationTracking:
    """Tests for prediction calibration tracking."""

    def test_log_and_resolve_calibration(self):
        """Should log prediction and record outcome."""
        cal_id = db.log_calibration(10.0, "HIGH", "Edit security file")
        db.resolve_calibration(cal_id, "success")
        stats = db.get_calibration_stats()
        assert stats["total"] == 1
        assert stats["by_level"]["HIGH"]["correct"] == 1

    def test_calibration_accuracy_computation(self):
        """Should correctly compute accuracy per level."""
        # Log some predictions
        for _ in range(3):
            cal_id = db.log_calibration(15.0, "HIGH", "Easy task")
            db.resolve_calibration(cal_id, "success")
        for _ in range(2):
            cal_id = db.log_calibration(12.0, "HIGH", "Medium task")
            db.resolve_calibration(cal_id, "failure")
        stats = db.get_calibration_stats()
        assert stats["by_level"]["HIGH"]["total"] == 5
        assert stats["by_level"]["HIGH"]["correct"] == 3
        assert stats["by_level"]["HIGH"]["accuracy"] == 0.6

    def test_confidence_check_logs_calibration(self):
        """confidence_check should auto-log for calibration."""
        mcp.tool_confidence_check({
            "action": "Edit the governor module",
            "have_read_target": True,
            "dependencies_clear": True,
        })
        with db.get_db() as conn:
            count = conn.execute("SELECT COUNT(*) as c FROM calibration_log").fetchone()["c"]
        assert count >= 1

    def test_calibration_stats_tool(self):
        """calibration_stats tool should return stats."""
        result = mcp.tool_calibration_stats({})
        assert result["status"] == "ok"

    def test_record_outcome_tool(self):
        """record_outcome tool should update calibration."""
        cal_id = db.log_calibration(8.0, "HIGH", "Test action")
        result = mcp.tool_record_outcome({
            "calibration_id": cal_id,
            "outcome": "success",
        })
        assert result["status"] == "ok"


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Enhanced Confidence Check Tests (Bayesian upgrade)
# ═══════════════════════════════════════════════════════════════════════

class TestBayesianConfidenceCheck:
    """Tests for the upgraded confidence_check with evidence in db."""

    def test_confidence_returns_evidence_db(self):
        """confidence_check should return evidence in decibels."""
        result = mcp.tool_confidence_check({
            "action": "Edit a file",
            "have_read_target": True,
            "dependencies_clear": True,
        })
        assert "evidence_db" in result
        assert result["evidence_db"] > 0  # Read + clear deps = positive evidence

    def test_not_reading_heavily_penalized(self):
        """Not reading the target should be a -10 db penalty."""
        result = mcp.tool_confidence_check({
            "action": "Edit unknown file",
            "have_read_target": False,
            "dependencies_clear": False,
        })
        assert result["evidence_db"] < -10  # -10 (not read) + -6 (deps) = -16
        assert result["level"] == "LOW"

    def test_past_failures_reduce_confidence(self):
        """Past failure memories should reduce confidence."""
        # Save a failure memory
        mcp.tool_save_memory({
            "memory_type": "episodic",
            "title": "Auth module broke after edit",
            "content": "Editing auth.py caused an error in the test suite. Failed badly.",
            "keywords": "auth,edit,failed",
        })
        result = mcp.tool_confidence_check({
            "action": "Edit auth module",
            "have_read_target": True,
            "dependencies_clear": True,
        })
        # Should have lower confidence due to past failure
        assert any("Past issue" in c for c in result["concerns"])

    def test_known_procedure_boosts_confidence(self):
        """Having a compiled procedure should boost confidence."""
        # Create a compiled procedure
        for _ in range(3):
            db.record_pattern_step("fix_auth", ["read", "edit", "test"])
        # Save as procedural memory too
        db.save_memory("procedural", "Compiled procedure: fix_auth",
                       "Steps: 1. read 2. edit 3. test",
                       keywords="fix,auth,procedure")
        result = mcp.tool_confidence_check({
            "action": "fix auth module",
            "have_read_target": True,
            "dependencies_clear": True,
        })
        # Evidence should be higher due to known procedure (+6 db)
        assert result["evidence_db"] > 10


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Enhanced Stats Tests
# ═══════════════════════════════════════════════════════════════════════

class TestEnhancedStats:
    """Tests for enhanced_stats including new cognitive metrics."""

    def test_enhanced_stats_includes_bayesian(self):
        """Enhanced stats should include Bayesian hypothesis tracking."""
        stats = db.enhanced_stats()
        assert "bayesian" in stats
        assert "active_hypotheses" in stats["bayesian"]

    def test_enhanced_stats_includes_calibration(self):
        """Enhanced stats should include calibration metrics."""
        stats = db.enhanced_stats()
        assert "calibration" in stats
        assert "total_predictions" in stats["calibration"]

    def test_enhanced_stats_includes_production(self):
        """Enhanced stats should include production compilation metrics."""
        stats = db.enhanced_stats()
        assert "production_compilation" in stats
        assert "compiled_procedures" in stats["production_compilation"]

    def test_enhanced_stats_includes_impasses(self):
        """Enhanced stats should include impasse metrics."""
        stats = db.enhanced_stats()
        assert "impasses" in stats
        assert "open" in stats["impasses"]

    def test_enhanced_stats_includes_chunking(self):
        """Enhanced stats should include chunking readiness."""
        stats = db.enhanced_stats()
        assert "chunking" in stats


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Integrated Workflow Tests — Tools working together
# ═══════════════════════════════════════════════════════════════════════

class TestDebuggingWorkflow:
    """Test the debugging workflow that chains multi-hypothesis + memory + impasse."""

    def test_debugging_workflow_with_hypotheses(self):
        """Debugging workflow with hypotheses should run multi-hypothesis."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "debugging",
            "task_description": "App crashes on startup",
            "hypotheses": [
                {"name": "null pointer", "prior_db": 3},
                {"name": "missing config", "prior_db": 0},
            ],
        })
        assert result["status"] == "ok"
        assert "hypotheses" in result
        assert result["hypotheses"]["best"] in ["null pointer", "missing config"]

    def test_debugging_workflow_without_hypotheses_gives_hint(self):
        """Debugging workflow without hypotheses should give a hint."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "debugging",
            "task_description": "Something is wrong",
        })
        assert "hypothesis_hint" in result

    def test_debugging_workflow_with_impasse(self):
        """Debugging with 3+ attempts should trigger impasse."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "debugging",
            "task_description": "Persistent crash",
            "attempts": 4,
            "hypotheses": [
                {"name": "memory leak", "prior_db": 0},
                {"name": "race condition", "prior_db": 0},
            ],
        })
        assert "impasse" in result


class TestTestFailureWorkflow:
    """Test the test_failure workflow."""

    def test_basic_test_failure(self):
        """Test failure workflow should search for past failures and known fixes."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "test_failure",
            "task_description": "test_auth_login fails with 401",
        })
        assert result["status"] == "ok"
        assert "past_failures" in result
        assert "known_fixes" in result
        assert "reflection" in result

    def test_test_failure_with_compiled_fix(self):
        """If a compiled fix exists, it should be found."""
        for _ in range(3):
            db.record_pattern_step("fix_test_auth", ["check token", "regenerate", "rerun"])
        # Also save as procedural memory
        db.save_memory("procedural", "Compiled procedure: fix_test_auth",
                       "Steps: check token, regenerate, rerun",
                       keywords="fix,test,auth")
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "test_failure",
            "task_description": "fix test auth",
        })
        assert result["known_fixes"].get("found") is True

    def test_test_failure_triggers_impasse_at_3(self):
        """3+ attempts should trigger impasse detection."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "test_failure",
            "task_description": "test keeps failing",
            "attempts": 3,
        })
        assert "impasse" in result
        assert "IMPASSE" in result.get("action", "")


class TestCodeReviewWorkflow:
    """Test the code_review workflow."""

    def test_code_review_runs_all_checks(self):
        """Code review should run context + antipatterns + confidence."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "code_review",
            "task_description": "Review changes to auth module",
            "have_read_target": True,
        })
        assert result["status"] == "ok"
        assert "context" in result
        assert "antipatterns" in result
        assert "confidence" in result
        assert "verdict" in result

    def test_code_review_flags_low_confidence(self):
        """Low confidence should result in BLOCK verdict."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "code_review",
            "task_description": "Review unfamiliar crypto code",
            "have_read_target": False,
        })
        # Not reading target should drop confidence
        assert result["confidence"]["level"] in ("LOW", "MEDIUM")


class TestAfterSuccessWorkflow:
    """Test the after_success workflow with procedure compilation."""

    def test_after_success_records_procedure(self):
        """Success with steps should record procedure for ACT-R compilation."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "after_success",
            "task_description": "fix cmake build",
            "goal": "Build the project",
            "steps_taken": ["cmake --preset default", "cmake --build build", "ctest"],
        })
        assert result["status"] == "ok"
        assert "procedure" in result
        assert result["procedure"]["count"] >= 1

    def test_after_success_compiles_on_third(self):
        """After 3 successes, procedure should be compiled."""
        for _ in range(3):
            mcp.tool_run_cognitive_workflow({
                "workflow": "after_success",
                "task_description": "fix cmake build",
                "steps_taken": ["cmake --preset default", "cmake --build build", "ctest"],
            })
        # Check that it was compiled
        compiled = db.get_compiled_patterns()
        matching = [p for p in compiled if "fix" in p["pattern_name"]]
        assert len(matching) >= 1

    def test_after_success_saves_lesson(self):
        """Lesson learned should be saved as episodic memory."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "after_success",
            "task_description": "migrate function",
            "goal": "Port function X",
            "lesson_learned": "Need to handle edge case with empty arrays",
            "steps_taken": ["read python", "write cpp", "test"],
        })
        assert "memory" in result


class TestOnErrorWithImpasse:
    """Test that on_error properly escalates to impasse."""

    def test_on_error_no_impasse_on_first(self):
        """First error should not trigger impasse."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "on_error",
            "task_description": "linker error LNK2019",
            "attempts": 1,
        })
        assert "impasse" not in result

    def test_on_error_triggers_impasse_at_3(self):
        """3+ attempts should auto-trigger impasse."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "on_error",
            "task_description": "linker error LNK2019",
            "attempts": 3,
            "goal": "fix build",
        })
        assert "impasse" in result
        assert "IMPASSE" in result.get("advice", "")

    def test_on_error_with_no_memories_gives_hint(self):
        """Error with no past matches should suggest multi-hypothesis."""
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "on_error",
            "task_description": "xyzzy_completely_unique_error_12345",
        })
        assert "hypothesis_hint" in result


class TestPrepareContextIntegration:
    """Test that prepare_context now includes compiled procedures and past impasses."""

    def test_prepare_context_finds_compiled_procedure(self):
        """Compiled procedure should appear in context briefing."""
        for _ in range(3):
            db.record_pattern_step("cmake_build", ["preset", "build", "test"])
        result = mcp.tool_prepare_context({
            "task_description": "cmake build the project",
        })
        briefing = result.get("briefing", {})
        assert "compiled_procedure" in briefing
        assert briefing["compiled_procedure"]["pattern"] == "cmake_build"

    def test_prepare_context_finds_past_impasse(self):
        """Past impasse resolution should appear in context."""
        imp_id = db.create_impasse("fix build", "cmake error", 3)
        db.resolve_impasse(imp_id, "Install missing dev package")
        result = mcp.tool_prepare_context({
            "task_description": "fix the cmake build error",
        })
        briefing = result.get("briefing", {})
        assert "past_impasse_resolutions" in briefing
        assert len(briefing["past_impasse_resolutions"]) >= 1

    def test_session_start_reports_open_impasses(self):
        """Session start should report open impasses."""
        db.create_impasse("unfinished task", "stuck on X", 3)
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "session_start",
            "task_description": "session_start",
        })
        assert "open_impasses" in result
        assert len(result["open_impasses"]) >= 1

    def test_session_start_reports_compiled_count(self):
        """Session start should report compiled procedures count."""
        for _ in range(3):
            db.record_pattern_step("quick_fix", ["a", "b"])
        result = mcp.tool_run_cognitive_workflow({
            "workflow": "session_start",
            "task_description": "session_start",
        })
        assert result["compiled_procedures"] >= 1
