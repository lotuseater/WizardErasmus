#include "tools/python_proxy_tools.h"

#include "tools/tool_base.h"
#include "tools/subprocess_runner.h"

#include <nlohmann/json.hpp>

#include <array>
#include <chrono>
#include <filesystem>
#include <format>
#include <fstream>
#include <random>
#include <string>
#include <unordered_set>

namespace wizard::tools {

using ai::ToolResult;
using ai::json;

namespace {

constexpr std::array<std::string_view, 16> kAllowedProxyTools{{
    "cognitive_pulse",
    "prepare_context",
    "save_memory",
    "recall_memories",
    "error_diagnosis",
    "run_cognitive_workflow",
    "tool_usage_stats",
    "project_detect",
    "codex_history_report",
    "memory_hygiene_report",
    "cache_hotspots",
    "cache_stats",
    "codex_preflight",
    "first_moves_predict",
    "first_moves_logic_advice",
    "first_moves_stats",
}};

std::string summarizePayload(const json& payload) {
    if (payload.contains("summary") && payload["summary"].is_string()) {
        return payload["summary"].get<std::string>();
    }
    if (payload.contains("message") && payload["message"].is_string()) {
        return payload["message"].get<std::string>();
    }
    if (payload.contains("status") && payload["status"].is_string()) {
        return std::format("status={}", payload["status"].get<std::string>());
    }
    return payload.dump(2);
}

class ScopedJsonTempFile {
public:
    ScopedJsonTempFile() {
        thread_local std::mt19937_64 rng(std::random_device{}());
        const auto now = std::chrono::steady_clock::now().time_since_epoch().count();
        const auto nonce = rng();
        path_ = std::filesystem::temp_directory_path() /
            std::format("wizard_python_proxy_{}_{}.json",
                        static_cast<unsigned long long>(now),
                        static_cast<unsigned long long>(nonce));
    }

    ~ScopedJsonTempFile() {
        if (path_.empty()) return;
        std::error_code ec;
        std::filesystem::remove(path_, ec);
    }

    bool write(const std::string& content) const {
        std::ofstream out(path_, std::ios::binary | std::ios::trunc);
        if (!out.is_open()) return false;
        out << content;
        return out.good();
    }

    const std::filesystem::path& path() const { return path_; }

private:
    std::filesystem::path path_;
};

ToolResult callPythonTool(const std::string& python_executable,
                          std::string tool_name,
                          const json& input) {
    if (!isPythonProxyToolAllowed(tool_name)) {
        return {false,
                std::format("Python proxy denylist hit: '{}'", tool_name),
                {{"error", "tool_not_allowlisted"}, {"tool", tool_name}}};
    }

    auto script = std::filesystem::current_path() / "src" / "mcp" / "call_tool.py";
    if (!std::filesystem::exists(script)) {
        return {false,
                std::format("Proxy script not found: {}", script.string()),
                {{"error", "missing_proxy_script"}, {"path", script.string()}}};
    }

    ScopedJsonTempFile temp_file;
    if (!temp_file.write(input.dump())) {
        return {false, "Failed to write proxy tool arguments", {}};
    }

    auto proc = runSubprocess(
        python_executable.empty() ? "python" : python_executable,
        {script.string(), tool_name, temp_file.path().string()},
        std::filesystem::current_path(),
        120);

    if (!proc) {
        return {false, proc.error(), {{"error", "proxy_spawn_failed"}}};
    }

    if (proc->timed_out) {
        return {false,
                std::format("Python tool '{}' timed out", tool_name),
                {{"error", "timeout"}, {"tool", tool_name}}};
    }

    auto payload = json::parse(proc->output, nullptr, false);
    if (payload.is_discarded()) {
        return {false,
                std::format("Python tool '{}' returned invalid JSON", tool_name),
                {{"error", "invalid_json"}, {"raw_output", proc->output}}};
    }

    if (proc->exit_code != 0 || (payload.is_object() && payload.contains("error"))) {
        std::string message;
        if (payload.is_object() && payload.contains("error")) {
            if (payload["error"].is_string()) {
                message = payload["error"].get<std::string>();
            } else {
                message = payload["error"].dump();
            }
        } else {
            message = proc->output.empty()
                ? std::format("Python tool '{}' failed", tool_name)
                : proc->output;
        }
        return {false, message, payload};
    }

    return {true, summarizePayload(payload), payload};
}

json schemaCognitivePulse() {
    return {
        {"type", "object"},
        {"properties", {
            {"user_input", {{"type", "string"}, {"description", "The user request or prompt"}}},
            {"action_type", {{"type", "string"}, {"description", "Task type: edit/build/test/debug/commit/research/review"}}},
            {"files_involved", {{"type", "string"}, {"description", "Comma-separated file hints"}}},
            {"cwd", {{"type", "string"}, {"description", "Working directory for project/session signals"}}},
            {"session_id", {{"type", "string"}, {"description", "Stable session identifier"}}}
        }},
        {"required", json::array({"user_input"})}
    };
}

json schemaPrepareContext() {
    return {
        {"type", "object"},
        {"properties", {
            {"task_description", {{"type", "string"}}},
            {"domain", {{"type", "string"}}}
        }},
        {"required", json::array({"task_description"})}
    };
}

json schemaSaveMemory() {
    return {
        {"type", "object"},
        {"properties", {
            {"memory_type", {{"type", "string"}}},
            {"title", {{"type", "string"}}},
            {"content", {{"type", "string"}}},
            {"category", {{"type", "string"}}},
            {"keywords", {{"type", "string"}}},
            {"project_scope", {{"type", "string"}}}
        }},
        {"required", json::array({"memory_type", "title", "content"})}
    };
}

json schemaRecallMemories() {
    return {
        {"type", "object"},
        {"properties", {
            {"query", {{"type", "string"}}},
            {"memory_type", {{"type", "string"}}},
            {"category", {{"type", "string"}}},
            {"max_results", {{"type", "integer"}}},
            {"project_scope", {{"type", "string"}}}
        }},
        {"required", json::array({"query"})}
    };
}

json schemaErrorDiagnosis() {
    return {
        {"type", "object"},
        {"properties", {
            {"error_text", {{"type", "string"}}},
            {"context", {{"type", "string"}}},
            {"domain", {{"type", "string"}}}
        }},
        {"required", json::array({"error_text"})}
    };
}

json schemaRunWorkflow() {
    return {
        {"type", "object"},
        {"properties", {
            {"workflow", {{"type", "string"}, {"description", "Workflow name"}}}
        }},
        {"required", json::array({"workflow"})},
        {"additionalProperties", true}
    };
}

json schemaToolUsageStats() {
    return {
        {"type", "object"},
        {"properties", json::object()}
    };
}

json schemaProjectDetect() {
    return {
        {"type", "object"},
        {"properties", {
            {"project_path", {{"type", "string"}}}
        }}
    };
}

json schemaCodexHistoryReport() {
    return {
        {"type", "object"},
        {"properties", {
            {"history_path", {{"type", "string"}}},
            {"sessions_dir", {{"type", "string"}}},
            {"session_sample_limit", {{"type", "integer"}}},
            {"top_n", {{"type", "integer"}}}
        }}
    };
}

json schemaMemoryHygieneReport() {
    return {
        {"type", "object"},
        {"properties", {
            {"db_path", {{"type", "string"}}},
            {"index_path", {{"type", "string"}}},
            {"sample_size", {{"type", "integer"}}}
        }}
    };
}

json schemaCacheHotspots() {
    return {
        {"type", "object"},
        {"properties", {
            {"since_days", {{"type", "integer"}}},
            {"agent", {{"type", "string"}}},
            {"include_test", {{"type", "boolean"}}}
        }}
    };
}

json schemaCacheStats() {
    return {
        {"type", "object"},
        {"properties", {
            {"since_days", {{"type", "integer"}}},
            {"agent", {{"type", "string"}}},
            {"breakdown", {{"type", "string"}}},
            {"group_by", {{"type", "string"}}},
            {"include_test", {{"type", "boolean"}}}
        }}
    };
}

json schemaCodexPreflight() {
    return {
        {"type", "object"},
        {"properties", {
            {"prompt", {{"type", "string"}}},
            {"cwd", {{"type", "string"}}},
            {"session_id", {{"type", "string"}}},
            {"file_hints", {{"type", "string"}, {"description", "Comma-separated file hints"}}}
        }},
        {"required", json::array({"prompt"})}
    };
}

json schemaFirstMovesPredict() {
    return {
        {"type", "object"},
        {"properties", {
            {"project_root", {{"type", "string"}, {"description", "Absolute path to the project root"}}},
            {"prompt", {{"type", "string"}, {"description", "User prompt to rank first reads/searches for"}}},
            {"use_embedding", {{"type", "boolean"}, {"default", true}, {"description", "Whether to use embedding nearest-neighbor hints when available. Default: true"}}},
            {"use_logic_overlay", {{"type", "boolean"}, {"default", true}, {"description", "Whether cached logic overlay candidates may be considered. Default: true for MCP direct use; pass false, or logic_mode=off, to disable."}}},
            {"logic_overlay_path", {{"type", "string"}, {"description", "Optional path to first_moves_logic_overlay.json"}}},
            {"logic_mode", {{"type", "string"}, {"enum", json::array({"off", "cached", "live_bounded", "live_relaxed", "auto"})}, {"default", "auto"}, {"description", "Logic mode: off, cached, live_bounded, live_relaxed, or auto. Default: auto."}}},
            {"logic_timeout_ms", {{"type", "integer"}, {"default", 1500}, {"description", "Per-reasoner live logic timeout in milliseconds. Default: 1500; explicit ProbLog/probability prompts may relax the internal auto budget."}}},
            {"topic_shards", {{"type", "string"}, {"enum", json::array({"off", "auto", "prefer"})}, {"default", "auto"}, {"description", "Topic shard mode: off, auto, or prefer. Default: auto"}}},
            {"logic_overlay_min_score", {{"type", "number"}, {"default", 0.85}, {"description", "Minimum logic overlay/advice score to accept. Default: 0.85"}}},
            {"logic_overlay_max_additions", {{"type", "integer"}, {"default", 1}, {"description", "Maximum logic overlay/advice read candidates to add. Default: 1"}}}
        }},
        {"required", json::array({"project_root", "prompt"})}
    };
}

json schemaFirstMovesLogicAdvice() {
    return {
        {"type", "object"},
        {"properties", {
            {"project_root", {{"type", "string"}, {"description", "Absolute path to the project root"}}},
            {"prompt", {{"type", "string"}, {"description", "User prompt to rank first reads/searches for"}}},
            {"existing_read_paths", {{"type", "array"}, {"description", "Read paths already selected by first_moves_predict"}}},
            {"logic_overlay_path", {{"type", "string"}, {"description", "Optional path to first_moves_logic_overlay.json"}}},
            {"logic_mode", {{"type", "string"}, {"description", "Logic mode: off, cached, live_bounded, live_relaxed, or auto"}}},
            {"max_additions", {{"type", "integer"}, {"description", "Maximum candidates to return"}}},
            {"min_score", {{"type", "number"}, {"description", "Minimum candidate score to accept"}}},
            {"timeout_ms", {{"type", "integer"}, {"description", "Per-reasoner live logic timeout in milliseconds"}}}
        }},
        {"required", json::array({"project_root", "prompt"})}
    };
}

json schemaFirstMovesStats() {
    return {
        {"type", "object"},
        {"properties", {
            {"project_root", {{"type", "string"}, {"description", "Absolute path to the project root"}}},
            {"logic_overlay_path", {{"type", "string"}, {"description", "Optional path to first_moves_logic_overlay.json"}}}
        }}
    };
}

} // anonymous namespace

bool isPythonProxyToolAllowed(std::string_view tool_name) {
    for (auto allowed : kAllowedProxyTools) {
        if (allowed == tool_name) {
            return true;
        }
    }
    return false;
}

void registerPythonProxyTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor,
    const std::string& python_executable) {

    auto register_proxy = [&](std::string name,
                              std::string description,
                              json input_schema) {
        registry.registerTool(makeGovernedTool(
            name,
            std::move(description),
            std::move(input_schema),
            governor,
            [python_executable, name](const json& input) {
                return callPythonTool(python_executable, name, input);
            }
        ));
    };

    register_proxy(
        "cognitive_pulse",
        "Deterministic cognitive preflight for every prompt. Scores risk, complexity, retry signals, and decides whether richer context is needed.",
        schemaCognitivePulse());
    register_proxy(
        "prepare_context",
        "Prepare ranked context from structured memory for a task when cognitive_pulse decides expansion is worth the cost.",
        schemaPrepareContext());
    register_proxy(
        "save_memory",
        "Persist structured memory for future recall across sessions and related projects.",
        schemaSaveMemory());
    register_proxy(
        "recall_memories",
        "Recall structured memories relevant to the current task or error.",
        schemaRecallMemories());
    register_proxy(
        "error_diagnosis",
        "Perform structured root-cause analysis for an error by combining memories, procedures, and prior failures.",
        schemaErrorDiagnosis());
    register_proxy(
        "run_cognitive_workflow",
        "Run a multi-step cognitive workflow such as session_start, before_edit, after_edit, or on_error.",
        schemaRunWorkflow());
    register_proxy(
        "tool_usage_stats",
        "Inspect tool usage patterns and transition statistics learned from prior sessions.",
        schemaToolUsageStats());
    register_proxy(
        "project_detect",
        "Detect project type, build system, and test framework for a directory.",
        schemaProjectDetect());
    register_proxy(
        "codex_history_report",
        "Report repeated Codex workflow families from local Codex artifacts.",
        schemaCodexHistoryReport());
    register_proxy(
        "memory_hygiene_report",
        "Combine memory audit, MEMORY index sync, and memory balance into one read-mostly health report.",
        schemaMemoryHygieneReport());
    register_proxy(
        "cache_hotspots",
        "Return cache hit and miss hotspots plus dominant miss reasons.",
        schemaCacheHotspots());
    register_proxy(
        "cache_stats",
        "Show cross-project tool-cache statistics and miss breakdowns.",
        schemaCacheStats());
    register_proxy(
        "codex_preflight",
        "Internal preflight wrapper entrypoint used by Codex middleware to build compact pre-task context.",
        schemaCodexPreflight());
    register_proxy(
        "first_moves_predict",
        "Predict ranked first reads/searches for a project and prompt before broad repo exploration.",
        schemaFirstMovesPredict());
    register_proxy(
        "first_moves_logic_advice",
        "Return cached or live Prolog/ProbLog first-move advice for a project and prompt.",
        schemaFirstMovesLogicAdvice());
    register_proxy(
        "first_moves_stats",
        "Report per-repo first_moves usage and hit statistics.",
        schemaFirstMovesStats());
}

} // namespace wizard::tools
