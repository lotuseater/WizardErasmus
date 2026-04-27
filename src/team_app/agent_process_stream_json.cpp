// Mechanical slice from agent_process.cpp — stream-json line dispatch.
// processStreamJsonLineLocked parses the Anthropic streaming envelope
// and updates per-turn state; isolating it lets the rest of agent_process
// avoid pulling nlohmann/json's parse template every rebuild.

#include "agent_process.h"

#include "agent_process_internal.h"
#include "team_types.h"
#include "team_types_helpers.h"

#include <Windows.h>

#include <nlohmann/json.hpp>

#include <string>

using json = nlohmann::json;
using namespace team_app_internal;

void AgentProcess::processStreamJsonLineLocked(std::string line) {
    while (!line.empty() && (line.back() == '\r' || line.back() == '\n')) {
        line.pop_back();
    }
    if (line.empty() || line.front() != '{') {
        return;
    }

    json event;
    try {
        event = json::parse(line);
    } catch (...) {
        return;
    }

    const std::string type = event.value("type", "");

    // stream_event wraps the inner Anthropic streaming events.
    if (type == "stream_event" && event.contains("event")) {
        const auto& inner = event["event"];
        const std::string inner_type = inner.value("type", "");

        if (inner_type == "content_block_delta") {
            if (inner.contains("delta")) {
                const auto& delta = inner["delta"];
                const std::string delta_type = delta.value("type", "");
                if (delta_type == "text_delta") {
                    std::string text = delta.value("text", "");
                    if (!text.empty()) {
                        currentRunResponse_ += text;
                        appendPlainLocked(text);
                    }
                } else if (delta_type == "thinking_delta") {
                    std::string thought = delta.value("thinking", "");
                    if (!thought.empty()) {
                        appendPlainLocked(thought);
                    }
                }
            }
            return;
        }
        if (inner_type == "message_start") {
            awaitingServerReply_ = true;
            serverTurnStarted_ = true;
            serverTurnStartedTick_ = static_cast<unsigned long long>(GetTickCount64());
            return;
        }
        if (inner_type == "message_stop") {
            awaitingServerReply_ = false;
            return;
        }
        if (inner_type == "content_block_start") {
            // Surface tool_use and thinking blocks as terminal markers so the
            // user sees the same cadence Claude shows in cmd/VS Code.
            if (inner.contains("content_block")) {
                const auto& block = inner["content_block"];
                const std::string block_type = block.value("type", "");
                if (block_type == "tool_use") {
                    appendPlainLocked("[Claude] tool: " + block.value("name", "unknown") + "\n");
                } else if (block_type == "thinking") {
                    appendPlainLocked("\n[thinking]\n");
                    inThinkingBlock_ = true;
                }
            }
            return;
        }
        if (inner_type == "content_block_stop") {
            if (inThinkingBlock_) {
                appendPlainLocked("\n[/thinking]\n");
                inThinkingBlock_ = false;
            }
            return;
        }
        return;
    }

    // Result event \xE2\x80\x94 marks the end of a response turn.
    if (type == "result") {
        const std::string subtype = event.value("subtype", "");
        const std::string session_id = event.value("session_id", "");
        if (!session_id.empty()) {
            streamJsonSessionId_ = session_id;
        }

        awaitingServerReply_ = false;
        serverTurnStarted_ = false;
        serverTurnStartedTick_ = 0;

        if (subtype == "success") {
            // When Claude uses tools, "result" only contains the LAST assistant
            // turn, not the full multi-turn output.  Prefer accumulated deltas
            // (which capture all turns) and only fall back to "result" if we
            // have no deltas at all (e.g. --include-partial-messages was off).
            if (currentRunResponse_.empty()) {
                std::string result_text = event.value("result", "");
                if (!result_text.empty()) {
                    currentRunResponse_ = result_text;
                }
            }
        } else {
            // Error result \xE2\x80\x94 treat as a failed run.
            std::string error_msg = event.value("error", "stream-json error: " + subtype);
            if (activeTask_) {
                failedRun_ = FailedRun{
                    .prompt = currentRunTask_ ? currentRunTask_->prompt : std::string(),
                    .tag = activeTask_->tag,
                    .detail = error_msg,
                    .exit_code = 0,
                    .likely_transient = looksTransientCodexFailure(error_msg),
                };
                activeTask_.reset();
                currentRunTask_.reset();
            }
            appendPlainLocked("\n[Team App] stream-json error: " + error_msg + "\n");
            runFinished_ = true;
            return;
        }

        // Complete the active task with the accumulated response.
        if (activeTask_) {
            std::string response = trim(currentRunResponse_);
            if (!response.empty()) {
                if (team_app::looksLikeProviderCapacityFailure(response)) {
                    failedRun_ = FailedRun{
                        .prompt = currentRunTask_ ? currentRunTask_->prompt : std::string(),
                        .tag = activeTask_->tag,
                        .detail = response,
                        .exit_code = 0,
                        .likely_transient = false,
                    };
                    status = AgentStatus::Error;
                } else {
                    completedPrompts_.push_back({
                        .tag = activeTask_->tag,
                        .response = response,
                    });
                    failedRun_.reset();
                }
            } else {
                failedRun_ = FailedRun{
                    .prompt = currentRunTask_ ? currentRunTask_->prompt : std::string(),
                    .tag = activeTask_->tag,
                    .detail = "stream-json returned empty response",
                    .exit_code = 0,
                    .likely_transient = false,
                };
            }
            activeTask_.reset();
            currentRunTask_.reset();
            currentRunResponse_.clear();
        }
        runFinished_ = true;
        return;
    }

    // System init event \xE2\x80\x94 capture session_id for future --resume.
    if (type == "system") {
        const std::string subtype = event.value("subtype", "");
        if (subtype == "init") {
            std::string sid = event.value("session_id", "");
            if (!sid.empty()) {
                streamJsonSessionId_ = sid;
                appendPlainLocked("[Team App] session: " + sid + "\n");
            }
        }
        return;
    }

    // Error events.
    if (type == "error") {
        std::string msg = event.value("error", event.value("message", ""));
        if (!msg.empty()) {
            appendPlainLocked("[Claude error] " + msg + "\n");
        }
    }

    // "assistant" events (non-partial) \xE2\x80\x94 show final content.
    if (type == "assistant" && event.contains("message")) {
        const auto& msg = event["message"];
        if (msg.contains("content") && msg["content"].is_array()) {
            for (const auto& block : msg["content"]) {
                if (block.value("type", "") == "text") {
                    std::string text = block.value("text", "");
                    if (!text.empty()) {
                        if (currentRunResponse_.empty() || !currentRunResponse_.ends_with(text)) {
                            currentRunResponse_ += text;
                            appendPlainLocked(text);
                        }
                    }
                }
            }
        }
    }
}
