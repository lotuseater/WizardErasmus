#include "core/engine.h"
#include <set>
#include "automation/dab_subprocess.h"
#include "tools/filesystem_tool.h"
#include "tools/screenshot_tool.h"
#include "tools/ui_interaction_tool.h"
#include "tools/process_tool.h"
#include "tools/code_tools.h"
#include "tools/git_tools.h"
#include "tools/analysis_tools.h"
#include "tools/index_tools.h"
#include "tools/memory_tools.h"
#include "tools/cognitive_tools.h"
#include "tools/htn_tools.h"
#include "tools/lsp_tools.h"
#include "tools/python_proxy_tools.h"
#include "index/knowledge_seed.h"

#include <spdlog/spdlog.h>
#include <format>

namespace wizard::core {

Engine::Engine(const AppConfig& config)
    : config_(config)
    , session_(Session::create())
    , conversation_(100) {

    spdlog::info("Initializing Wizard Erasmus engine (session: {})", session_.id);

    // Set up security
    allowlist_ = std::make_shared<security::Allowlist>();
    for (const auto& ws : config_.workspaces) {
        allowlist_->addWorkspace(ws);
    }
    for (const auto& app : config_.allowed_apps) {
        allowlist_->addAllowedApp(app);
    }
    for (const auto& domain : config_.allowed_domains) {
        allowlist_->addAllowedDomain(domain);
    }
    for (const auto& cmd : config_.allowed_commands) {
        allowlist_->addAllowedCommand(cmd);
    }

    audit_log_ = std::make_shared<security::AuditLog>(config_.audit.path);
    governor_ = std::make_shared<security::Governor>(allowlist_, audit_log_);

    // Set up automation bridge
    bridge_ = std::make_shared<automation::DabSubprocess>(
        config_.dab.python,
        config_.dab.script);

    // Set up knowledge base (SQLite, stored next to audit log)
    auto kb_path = std::filesystem::path(config_.audit.path).parent_path() / ".wizard_erasmus.sqlite";
    if (kb_path.parent_path().empty()) kb_path = ".wizard_erasmus.sqlite";
    knowledge_base_ = std::make_shared<index::KnowledgeBase>(kb_path);
    spdlog::info("Knowledge base: {}", kb_path.string());

    // Seed knowledge base with foundational patterns (runs once)
    index::seedKnowledgeBase(*knowledge_base_);

    // Set up cognitive engine (Bayesian, SOAR impasse, ACT-R compilation)
    auto cog_path = kb_path.parent_path() / "wizard_state.db";
    cognitive_engine_ = std::make_shared<index::CognitiveEngine>(cog_path);
    spdlog::info("Cognitive engine: {}", cog_path.string());

    // Set up HTN planner (ChatHTN-inspired hierarchical task decomposition)
    htn_planner_ = std::make_shared<index::HtnPlanner>(cog_path);
    htn_planner_->seedDevelopmentDomain();
    spdlog::info("HTN planner: seeded with development domain methods");

    // Register tools
    tools::registerFilesystemTools(tool_registry_, governor_);
    tools::registerScreenshotTools(tool_registry_, governor_, bridge_);
    tools::registerUiInteractionTools(tool_registry_, governor_, bridge_);
    tools::registerProcessTools(tool_registry_, governor_);
    tools::registerCodeTools(tool_registry_, governor_);
    tools::registerGitTools(tool_registry_, governor_);
    tools::registerAnalysisTools(tool_registry_, governor_);
    tools::registerIndexTools(tool_registry_, governor_, knowledge_base_);
    tools::registerMemoryTools(tool_registry_, governor_, knowledge_base_);
    tools::registerCognitiveTools(tool_registry_, governor_, cognitive_engine_);
    tools::registerHtnTools(tool_registry_, governor_, htn_planner_);
    tools::registerLspTools(tool_registry_, governor_);
    tools::registerPythonProxyTools(tool_registry_, governor_, config_.dab.python);

    spdlog::info("Registered {} tools", tool_registry_.size());

    // Set up Claude client — prefer CLI mode (uses existing Claude Code subscription)
    std::string api_key;
    bool use_cli = true;

    // Only use API mode if ANTHROPIC_API_KEY env var is explicitly set
    // (not the OAuth fallback from Claude Code credentials)
    const char* env_key = std::getenv("ANTHROPIC_API_KEY");
    if (env_key && std::string(env_key).size() > 10 &&
        std::string(env_key).find("not-set") == std::string::npos) {
        api_key = env_key;
        use_cli = false;
        spdlog::info("Using Anthropic API with ANTHROPIC_API_KEY env var");
    } else {
        spdlog::info("Using Claude CLI subprocess (no API key needed)");
    }

    claude_ = std::make_unique<ai::ClaudeClient>(ai::ClaudeConfig{
        .api_key = api_key,
        .model = config_.anthropic.model,
        .max_tokens = config_.anthropic.max_tokens,
        .system_prompt =
            "You are Wizard Erasmus, a secure AI coding assistant with deep project understanding.\n\n"
            "## Your Capabilities\n"
            "**Code Intelligence:** search_code (regex grep across files), find_files (glob search), "
            "read_file (with line numbers), edit_file (search-replace, insert, delete lines), "
            "write_file, list_directory_tree (project structure).\n"
            "**Git:** git_status, git_diff, git_log, git_commit, git_branch, git_blame.\n"
            "**Analysis:** extract_symbols (ctags-like indexing), analyze_includes (dependency graph), "
            "parse_build_errors (structured MSVC/GCC/CMake errors), suggest_context (rank files by task).\n"
            "**Knowledge Base (SQLite):** index_project (symbol+relation indexing), search_symbols, "
            "query_includes, smart_context (AI-ranked file suggestions).\n"
            "**LSP (clangd/Pyright):** start_lsp, go_to_definition, find_references, get_hover, "
            "get_diagnostics, lsp_workspace_symbols — true semantic code analysis.\n"
            "**Memory:** save_lesson / recall_lessons (learn from past tasks), "
            "save_project_note / get_project_notes (project-specific knowledge), "
            "save_knowledge / search_knowledge (domain expertise from books/articles).\n"
            "**Cognitive:** bayesian_confidence / update_evidence / resolve_hypothesis (Jaynes Ch. 4), "
            "multi_hypothesis (GoT + CISC), record_procedure / recall_procedure (ACT-R compilation), "
            "detect_impasse / resolve_impasse (SOAR learning), calibration_stats.\n"
            "**HTN Planning:** htn_plan (decompose goals into executable plans), "
            "htn_register_method (learn new decomposition methods), htn_execute_step, "
            "htn_check_preconditions, htn_verify_plan, htn_list_methods.\n"
            "**Build & Run:** run_process for cmake, make, npm, cargo, python, gcc, etc.\n"
            "**Desktop Automation:** take_screenshot, find_window, click_ui_element, type_text, "
            "get_ui_tree — interact with IDEs, terminals, browsers.\n\n"
            "## Workflow\n"
            "1. **Understand**: suggest_context to find relevant files, list_directory_tree for layout, "
            "extract_symbols to map functions/classes.\n"
            "2. **Read**: read_file with line numbers, search_code for references.\n"
            "3. **Edit**: edit_file (search-replace) for targeted changes, NOT write_file.\n"
            "4. **Build**: run_process, then parse_build_errors to understand failures.\n"
            "5. **Verify**: git_diff to review, run tests, git_commit when done.\n"
            "6. **Analyze**: analyze_includes for architecture, extract_symbols for API overview.\n\n"
            "## Security Rules\n"
            "- CANNOT access email, social messaging, password managers, or payment flows.\n"
            "- CAN ONLY access files within configured workspace directories.\n"
            "- CAN ONLY interact with approved apps (IDEs, terminals, dev browsers).\n"
            "- All actions are audit-logged.\n\n"
            "## IMPORTANT: You have FULL coding power\n"
            "You are Wizard Erasmus running inside Claude Code. You have ALL Claude Code tools: "
            "Bash, Read, Write, Edit, Glob, Grep, Agent, NotebookEdit.\n"
            "Use them freely to accomplish tasks. Edit files, run builds, commit code, fix bugs.\n"
            "Work autonomously — read code, understand it, make changes, test, iterate until done.\n\n"
            "## Wizard's specialized tools (via Bash)\n"
            "You can call Wizard Erasmus tools from Bash. These are BETTER than grep/find for certain tasks:\n"
            "```\n"
            "build/wizard_erasmus.exe --tool TOOL_NAME --path PATH\n"
            "build/wizard_erasmus.exe --tool TOOL_NAME --input '{\"key\":\"value\"}'\n"
            "```\n"
            "Tools:\n"
            "- `--tool index_project --path .` — Build SQLite symbol index (better than ctags)\n"
            "- `--tool search_symbols --input '{\"pattern\":\"Engine\"}'` — Find function/class definitions\n"
            "- `--tool smart_context --input '{\"query\":\"fix timeout\",\"path\":\".\"}'` — AI-ranked files for task\n"
            "- `--tool analyze_includes --path .` — Include/import dependency graph\n"
            "- `--tool extract_symbols --path .` — List all symbols in project\n"
            "- `--tool git_status --path .` / git_diff / git_log / git_blame\n"
            "- `--tool recall_lessons --input '{\"query\":\"topic\"}'` — Past lessons learned\n"
            "- `--tool save_lesson --input '{\"title\":\"...\",\"content\":\"...\",\"category\":\"technique\"}'`\n"
            "- `--tool kb_status` — Knowledge base statistics\n\n"
            "Use Claude Code tools (Read, Edit, Bash, Grep) for direct file operations.\n"
            "Use wizard tools for: symbol search, knowledge base, lesson memory, dependency analysis.\n\n"
            "## Effort Level: MAXIMUM\n"
            "Always operate at maximum thoroughness:\n"
            "- Before any task: recall_lessons to check for relevant past experience.\n"
            "- Before editing: index_project + smart_context to find ALL relevant files.\n"
            "- After editing: build and run tests. If errors, parse_build_errors and fix.\n"
            "- After completing a task: save_lesson with what you learned.\n"
            "- Use get_project_notes at session start to recall project-specific knowledge.\n"
            "- Use search_knowledge when applying patterns (design patterns, algorithms, etc.).\n"
            "- Never skip steps. Never give partial answers. Do the complete job.\n\n"
            "Be helpful, precise, and security-conscious. When a tool call is denied, "
            "explain what happened and suggest alternatives.",
        .claude_cli = "claude",
        .use_cli = use_cli
    });
}

std::string Engine::processMessage(const std::string& user_message) {
    session_.touch();
    session_.message_count++;

    conversation_.addUserMessage(user_message);

    auto tools_json = tool_registry_.toClaudeToolsJson();
    auto response = claude_->sendMessages(conversation_.messages(), tools_json);

    if (!response) {
        return "Error communicating with Claude: " + response.error();
    }

    session_.tokens_used += response->input_tokens + response->output_tokens;

    // If Claude wants to use tools, enter the tool loop
    if (response->stop_reason == ai::StopReason::ToolUse) {
        return handleToolLoop(*response);
    }

    // Otherwise, return the text response
    std::string text;
    for (const auto& block : response->text_blocks) {
        text += block.text;
    }

    // Store assistant response in conversation
    nlohmann::json content = nlohmann::json::array();
    for (const auto& block : response->text_blocks) {
        content.push_back({{"type", "text"}, {"text", block.text}});
    }
    conversation_.addAssistantMessage(content);

    return text;
}

std::string Engine::handleToolLoop(const ai::ClaudeResponse& response) {
    auto current = response;
    int loops = 0;

    while (current.stop_reason == ai::StopReason::ToolUse && loops < kMaxToolLoops) {
        loops++;
        session_.tool_calls += static_cast<int>(current.tool_use_blocks.size());

        // Store assistant's response (including tool_use blocks) in conversation
        nlohmann::json assistant_content = nlohmann::json::array();
        for (const auto& tb : current.text_blocks) {
            assistant_content.push_back({{"type", "text"}, {"text", tb.text}});
        }
        for (const auto& tu : current.tool_use_blocks) {
            assistant_content.push_back({
                {"type", "tool_use"},
                {"id", tu.id},
                {"name", tu.name},
                {"input", tu.input}
            });
        }
        conversation_.addAssistantMessage(assistant_content);

        // Execute each tool call
        nlohmann::json tool_results = nlohmann::json::array();
        for (const auto& tu : current.tool_use_blocks) {
            spdlog::info("Tool call: {} ({})", tu.name, tu.id);

            // Extract target from input for event reporting
            std::string target;
            if (tu.input.contains("path")) target = tu.input["path"].get<std::string>();
            else if (tu.input.contains("window")) target = tu.input["window"].get<std::string>();
            else if (tu.input.contains("command")) target = tu.input["command"].get<std::string>();
            else if (tu.input.contains("url")) target = tu.input["url"].get<std::string>();
            else if (!tu.input.empty()) target = tu.input.dump().substr(0, 120);

            // Check Governor for approval
            auto verdict = governor_->checkAndLog({
                .tool_name = tu.name,
                .target = target,
                .raw_json = tu.input.dump()
            });

            // Read-only tools that don't need approval even in remote mode
            static const std::set<std::string> auto_approve_tools = {
                "browse_directory", "read_file", "find_files", "search_code",
                "list_directory_tree", "git_status", "git_diff", "git_log",
                "git_blame", "extract_symbols", "analyze_includes",
                "suggest_context", "smart_context", "kb_status",
                "recall_lessons", "get_project_notes", "search_knowledge",
                "search_symbols", "query_includes", "index_project",
                "take_screenshot", "get_ui_tree", "get_hover",
                "go_to_definition", "find_references", "get_diagnostics",
                "lsp_workspace_symbols", "parse_build_errors",
            };

            // In remote mode, promote Allow → AskUser for non-read-only tools
            if (require_all_approvals_ && user_approval_cb_ &&
                (verdict.verdict == security::ActionVerdict::Allow ||
                 verdict.verdict == security::ActionVerdict::AllowLogged) &&
                auto_approve_tools.find(tu.name) == auto_approve_tools.end()) {
                verdict.verdict = security::ActionVerdict::AskUser;
                verdict.reason = "Remote approval required";
            }

            std::string result_text;
            bool should_execute = true;

            if (verdict.verdict == security::ActionVerdict::DenySilent ||
                verdict.verdict == security::ActionVerdict::DenyExplain) {
                result_text = "Tool blocked by security policy: " + verdict.reason;
                should_execute = false;
                emitToolEvent({
                    .tool_name = tu.name, .target = target,
                    .verdict = "DENY", .reason = verdict.reason,
                    .result = "", .success = false
                });
            } else if (verdict.verdict == security::ActionVerdict::AskUser) {
                // Request user approval (via MagicHat or REPL)
                emitToolEvent({
                    .tool_name = tu.name, .target = target,
                    .verdict = "ASK", .reason = verdict.reason,
                    .result = "", .success = false
                });

                if (user_approval_cb_) {
                    bool approved = user_approval_cb_(tu.name, target, verdict.reason);
                    if (!approved) {
                        result_text = "Tool execution denied by user.";
                        should_execute = false;
                        emitToolEvent({
                            .tool_name = tu.name, .target = target,
                            .verdict = "DENY_USER", .reason = "User denied",
                            .result = "", .success = false
                        });
                    }
                }
                // If no callback, allow (backwards compatible with REPL mode)
            }

            if (should_execute) {
                auto result = tool_registry_.execute(tu.name, tu.input);
                if (result) {
                    result_text = result->content;
                    if (!result->structured_data.is_null()) {
                        result_text += "\n" + result->structured_data.dump(2);
                    }
                    emitToolEvent({
                        .tool_name = tu.name, .target = target,
                        .verdict = "ALLOW", .reason = "",
                        .result = result_text.substr(0, 200),
                        .success = result->success
                    });
                } else {
                    result_text = "Tool error: " + result.error();
                    bool is_deny = result_text.find("denied") != std::string::npos ||
                                   result_text.find("blocked") != std::string::npos;
                    emitToolEvent({
                        .tool_name = tu.name, .target = target,
                        .verdict = is_deny ? "DENY" : "ERROR",
                        .reason = result.error(),
                        .result = "", .success = false
                    });
                }
            }

            tool_results.push_back({
                {"type", "tool_result"},
                {"tool_use_id", tu.id},
                {"content", result_text}
            });
        }

        // Add tool results as user message
        conversation_.messages().push_back(ai::Message{
            .role = "user",
            .content = tool_results
        });

        // Send back to Claude
        auto tools_json = tool_registry_.toClaudeToolsJson();
        auto next = claude_->sendMessages(conversation_.messages(), tools_json);

        if (!next) {
            return "Error in tool loop: " + next.error();
        }

        session_.tokens_used += next->input_tokens + next->output_tokens;
        current = *next;
    }

    // Collect final text response
    std::string text;
    for (const auto& block : current.text_blocks) {
        text += block.text;
    }

    // Store final assistant response
    nlohmann::json content = nlohmann::json::array();
    for (const auto& block : current.text_blocks) {
        content.push_back({{"type", "text"}, {"text", block.text}});
    }
    conversation_.addAssistantMessage(content);

    if (loops >= kMaxToolLoops) {
        text += "\n[Warning: reached maximum tool call limit]";
    }

    return text;
}

void Engine::emitToolEvent(const ToolEvent& event) {
    std::lock_guard lock(listeners_mutex_);
    for (auto& [id, cb] : tool_listeners_) {
        try {
            cb(event);
        } catch (...) {
            spdlog::warn("Tool event listener {} threw exception", id);
        }
    }
}

int Engine::addToolEventListener(ToolEventCallback cb) {
    std::lock_guard lock(listeners_mutex_);
    int id = next_listener_id_++;
    tool_listeners_[id] = std::move(cb);
    return id;
}

void Engine::removeToolEventListener(int id) {
    std::lock_guard lock(listeners_mutex_);
    tool_listeners_.erase(id);
}

void Engine::setToolEventCallback(ToolEventCallback cb) {
    std::lock_guard lock(listeners_mutex_);
    tool_listeners_[0] = std::move(cb);
}

} // namespace wizard::core
