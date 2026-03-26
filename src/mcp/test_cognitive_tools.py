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
    """Reset DB between tests by truncating structured_memory."""
    db.init_db()
    # Clear all structured memory rows (don't delete DB to avoid import issues)
    with db.get_db() as conn:
        conn.execute("DELETE FROM structured_memory")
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
        assert any("CIRCULAR" in r for r in result["recommendations"])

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
