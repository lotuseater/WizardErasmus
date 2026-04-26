#include "app_window.h"

#include "launch_profile_utils.h"
#include "platform_utils.h"
#include "resources.h"
#include "team_workflow_state.h"

#include <wininet.h>

#include <algorithm>
#include <cstdlib>
#include <exception>
#include <optional>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

#pragma comment(lib, "wininet.lib")

using namespace team_app;

namespace {

using team_app::findTreeAgent;
using team_app::isLeaderId;
using team_app::isPrimaryWorkerId;
using team_app::isSubworkerId;
using team_app::toLowerCopy;
using team_app::trimCopy;

constexpr unsigned long long kNetworkFullProbeIntervalMs = 60000;

std::string describeCurrentExceptionLocal() {
    try {
        auto eptr = std::current_exception();
        if (eptr) {
            std::rethrow_exception(eptr);
        }
    } catch (const std::exception& ex) {
        return ex.what();
    } catch (...) {
        return "unknown non-std exception";
    }
    return "no active exception";
}

std::vector<std::string> staleFailoverCandidateAgentIdsLocal(const TeamWorkflowState& wf) {
    std::vector<std::string> candidates;
    for (const auto& [agent_id, pending] : wf.pending_agent_resumes) {
        if (pending.detail.find("automatically switched this agent to Codex") != std::string::npos) {
            candidates.push_back(agent_id);
        }
    }
    return candidates;
}

std::wstring displayNameForAgentIdLocal(std::string_view agent_id) {
    if (agent_id == "erasmus") {
        return L"Erasmus";
    }
    if (agent_id == "fenrus") {
        return L"Fenrus";
    }
    if (agent_id == kEranaId) {
        return L"Erana";
    }
    if (agent_id.find("worker-") == 0) {
        size_t worker_num_pos = std::string_view("worker-").size();
        size_t subworker_pos = agent_id.find("-subworker-");
        if (subworker_pos == std::string_view::npos) {
            return L"Worker " + utf8ToWidePortable(std::string(agent_id.substr(worker_num_pos)));
        }
        std::wstring worker_num = utf8ToWidePortable(std::string(agent_id.substr(
            worker_num_pos,
            subworker_pos - worker_num_pos)));
        std::wstring subworker_num = utf8ToWidePortable(std::string(agent_id.substr(
            subworker_pos + std::string_view("-subworker-").size())));
        return L"Subworker " + worker_num + L"." + subworker_num;
    }
    return utf8ToWidePortable(std::string(agent_id));
}

std::optional<bool> connectivityOverrideFromEnvLocal() {
    const char* raw = std::getenv("WIZARD_TEAM_APP_CONNECTIVITY_OVERRIDE");
    if (!raw) {
        return std::nullopt;
    }

    std::string value = toLowerCopy(trimCopy(std::string(raw)));
    if (value == "1" || value == "true" || value == "online" || value == "up") {
        return true;
    }
    if (value == "0" || value == "false" || value == "offline" || value == "down") {
        return false;
    }
    return std::nullopt;
}

unsigned long long envUnsignedLongLongOrDefaultLocal(const char* name, unsigned long long fallback) {
    const char* raw = std::getenv(name);
    if (!raw || !*raw) {
        return fallback;
    }
    try {
        return std::stoull(raw);
    } catch (...) {
        return fallback;
    }
}

bool probeReachableHttpUrlLocal(HINTERNET session, const wchar_t* url) {
    constexpr DWORD kFlags =
        INTERNET_FLAG_RELOAD |
        INTERNET_FLAG_NO_CACHE_WRITE |
        INTERNET_FLAG_NO_COOKIES |
        INTERNET_FLAG_NO_UI |
        INTERNET_FLAG_KEEP_CONNECTION;

    HINTERNET request = InternetOpenUrlW(session, url, nullptr, 0, kFlags, 0);
    if (!request) {
        return false;
    }

    DWORD status_code = 0;
    DWORD status_size = sizeof(status_code);
    bool reachable = true;
    if (HttpQueryInfoW(request, HTTP_QUERY_STATUS_CODE | HTTP_QUERY_FLAG_NUMBER,
        &status_code, &status_size, nullptr)) {
        reachable = status_code >= 100 && status_code < 600;
    }

    InternetCloseHandle(request);
    return reachable;
}

} // namespace

bool AppWindow::probeNetworkAvailability() const {
    if (auto override = connectivityOverrideFromEnvLocal()) {
        return *override;
    }

    DWORD flags = 0;
    if (!InternetGetConnectedState(&flags, 0)) {
        return false;
    }

    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    if (wf_->network_available &&
        last_full_network_probe_tick_ != 0 &&
        now_tick > last_full_network_probe_tick_ &&
        now_tick - last_full_network_probe_tick_ < kNetworkFullProbeIntervalMs) {
        return true;
    }

    HINTERNET session = InternetOpenW(L"WizardTeamApp/1.0", INTERNET_OPEN_TYPE_PRECONFIG, nullptr, nullptr, 0);
    if (!session) {
        return true;
    }

    DWORD timeout_ms = static_cast<DWORD>(
        envUnsignedLongLongOrDefaultLocal("WIZARD_TEAM_APP_NETWORK_PROBE_TIMEOUT_MS", 750));
    InternetSetOptionW(session, INTERNET_OPTION_CONNECT_TIMEOUT, &timeout_ms, sizeof(timeout_ms));
    InternetSetOptionW(session, INTERNET_OPTION_RECEIVE_TIMEOUT, &timeout_ms, sizeof(timeout_ms));
    InternetSetOptionW(session, INTERNET_OPTION_SEND_TIMEOUT, &timeout_ms, sizeof(timeout_ms));

    static constexpr const wchar_t* kConnectivityUrls[] = {
        L"https://api.openai.com/v1/models",
        L"https://chatgpt.com",
        L"https://www.google.com/generate_204",
        L"http://www.msftconnecttest.com/connecttest.txt",
    };

    bool reachable = false;
    for (const auto* url : kConnectivityUrls) {
        if (probeReachableHttpUrlLocal(session, url)) {
            reachable = true;
            break;
        }
    }
    InternetCloseHandle(session);
    if (reachable) {
        last_full_network_probe_tick_ = now_tick;
    }
    return reachable;
}

int AppWindow::resumePendingAgentPrompts(const std::wstring& trigger_source, bool automatic_only) {
    if (automatic_only && !wf_->network_available) {
        return 0;
    }

    // Manual resume is the natural point to drop stale failover overrides so
    // the next launch picks the user's current default launcher instead of
    // looping on an old failover preset. Automatic retries must keep the
    // fresh restore-time failover override intact.
    if (!automatic_only) {
        const auto stale_failover_candidates = staleFailoverCandidateAgentIdsLocal(*wf_);
        const auto reset_ids = team_app::clearStaleFailoverOverridesPortable(
            agent_overrides_, default_profile_, stale_failover_candidates);
        for (const auto& agent_id : reset_ids) {
            addChatLine(L"System",
                displayNameForAgentIdLocal(agent_id) +
                    L" reverted to the default " +
                    toWide(launchPresetName(default_profile_.preset)) +
                    L" launcher before retrying.",
                kDimText);
        }
        if (!reset_ids.empty()) {
            syncTerminalTabs();
        }
    }

    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    std::vector<std::string> resumable_ids;
    for (const auto& [agent_id, pending] : wf_->pending_agent_resumes) {
        if (!automatic_only) {
            resumable_ids.push_back(agent_id);
            continue;
        }
        if (!pending.automatic_retry) {
            continue;
        }
        if (pending.wait_for_network && !wf_->network_available) {
            continue;
        }
        if (pending.next_retry_tick != 0 && pending.next_retry_tick > now_tick) {
            continue;
        }
        resumable_ids.push_back(agent_id);
    }
    if (resumable_ids.empty()) {
        if (!automatic_only) {
            if (wf_->phase == Phase::Complete && wf_->pending_agent_resumes.empty()) {
                addChatLine(
                    L"System",
                    L"No paused agent task is waiting. This restored session is already complete; describe the next follow-up task instead of typing 'go on'.",
                    kDimText);
            } else {
                addChatLine(L"System", L"No paused agent task was available to resume.", kDimText);
            }
        }
        return 0;
    }

    int resumed = 0;
    for (const auto& agent_id : resumable_ids) {
        auto it = wf_->pending_agent_resumes.find(agent_id);
        if (it == wf_->pending_agent_resumes.end()) {
            continue;
        }
        auto exhaust_retry = [&](const std::wstring& label) {
            it->second.automatic_retry = false;
            it->second.wait_for_network = false;
            it->second.next_retry_tick = 0;
            if (it->second.resume_attempts < kMaxAutomaticResumeAttempts) {
                it->second.resume_attempts = kMaxAutomaticResumeAttempts;
            }
            const std::string suffix =
                " Automatic retry exhausted after " +
                std::to_string(it->second.resume_attempts) +
                " attempts; waiting for manual resume or leader redirection.";
            if (it->second.detail.find("Automatic retry exhausted") == std::string::npos) {
                it->second.detail = trimCopy(it->second.detail + suffix);
            }
            updateAgentStatus(agent_id, "paused");
            addChatLine(L"System",
                        label + L" automatic retry exhausted. Type 'go on' or let a leader redirect the work.",
                        kErrorColor);
        };
        if (completionReviewReachedLimit(agent_id)) {
            wf_->pending_agent_resumes.erase(agent_id);
            continue;
        }
        PendingResume pending = it->second;
        if (trimCopy(pending.prompt).empty()) {
            it->second.automatic_retry = false;
            it->second.wait_for_network = false;
            it->second.next_retry_tick = 0;
            updateAgentStatus(agent_id, "paused");
            continue;
        }

        const TreeAgent* agent = findTreeAgent(wf_->tree_agents, agent_id);
        std::wstring label = agent ? agent->label : displayNameForAgentIdLocal(agent_id);
        std::string role = agent ? agent->role : "worker";
        std::string cwd = wf_->target_project_path.empty() ? "." : wf_->target_project_path;
        std::string process_id = ensureAgentSession(agent_id, label, role, cwd);
        if (process_id.empty()) {
            if (automatic_only) {
                const std::string failure_detail = codexStartupPauseDetail(agent_id);
                it->second.detail = failure_detail;
                it->second.wait_for_network = !wf_->network_available;
                if (shouldConsumeAutomaticResumeAttempt(
                        wf_->trust_status, wf_->mcp_status, failure_detail)) {
                    it->second.resume_attempts += 1;
                    if (it->second.resume_attempts >= kMaxAutomaticResumeAttempts) {
                        exhaust_retry(label);
                    } else {
                        it->second.next_retry_tick =
                            now_tick + automaticResumeRetryDelayMs(it->second.resume_attempts);
                        updateAgentStatus(agent_id, "paused");
                    }
                } else {
                    it->second.next_retry_tick =
                        now_tick + automaticResumeRetryDelayMs(it->second.resume_attempts);
                    updateAgentStatus(agent_id, "paused");
                }
            } else {
                preserveCodexPromptForRetry(agent_id, label, pending.prompt, pending.tag);
            }
            continue;
        }
        if (!queueRuntimePrompt(process_id, pending.prompt, pending.tag)) {
            if (automatic_only) {
                const std::string failure_detail = codexStartupPauseDetail(agent_id);
                it->second.detail = failure_detail;
                it->second.wait_for_network = !wf_->network_available;
                if (shouldConsumeAutomaticResumeAttempt(
                        wf_->trust_status, wf_->mcp_status, failure_detail)) {
                    it->second.resume_attempts += 1;
                    if (it->second.resume_attempts >= kMaxAutomaticResumeAttempts) {
                        exhaust_retry(label);
                    } else {
                        it->second.next_retry_tick =
                            now_tick + automaticResumeRetryDelayMs(it->second.resume_attempts);
                        updateAgentStatus(agent_id, "paused");
                    }
                } else {
                    it->second.next_retry_tick =
                        now_tick + automaticResumeRetryDelayMs(it->second.resume_attempts);
                    updateAgentStatus(agent_id, "paused");
                }
            } else {
                preserveCodexPromptForRetry(agent_id, label, pending.prompt, pending.tag);
            }
            continue;
        }

        ++wf_->token_metrics.total_agent_calls;
        std::wstring notice = L"Resuming " + label + L" after ";
        if (automatic_only) {
            if (pending.wait_for_network) {
                notice += L"network connectivity recovered.";
            } else {
                notice += L"a transient CLI exec failure.";
            }
        } else {
            notice += trigger_source + L" requested continuation.";
        }
        addChatLine(L"System", notice, kDimText);

        if (isLeaderId(agent_id)) {
            updateAgentStatus(agent_id, leaderBaselineStatus(agent_id));
        } else if (isPrimaryWorkerId(agent_id)) {
            auto state_it = wf_->worker_subplan_states.find(agent_id);
            if (state_it != wf_->worker_subplan_states.end()) {
                if (wf_->worker_finished[agent_id]) {
                    updateAgentStatus(agent_id, "done");
                } else if (state_it->second.synthesis_started) {
                    updateAgentStatus(agent_id, "synthesizing");
                } else if (state_it->second.subworkers_launched) {
                    updateAgentStatus(agent_id, "supervising");
                } else {
                    updateAgentStatus(agent_id, "planning");
                }
            } else {
                updateAgentStatus(agent_id, "working");
            }
        } else if (isSubworkerId(agent_id)) {
            updateAgentStatus(agent_id, "working");
        } else {
            updateAgentStatus(agent_id, "working");
        }

        wf_->pending_agent_resumes.erase(agent_id);
        ++resumed;
    }
    return resumed;
}

void AppWindow::monitorConnectivityAndResume() {
    // Only probe when there's a reason to: either we think the network is down,
    // or there are agents waiting for connectivity. When the network is healthy
    // and nothing is waiting, skip the expensive HTTP probe entirely.
    bool have_waiting_resumes = false;
    for (const auto& [id, pending] : wf_->pending_agent_resumes) {
        if (pending.wait_for_network) {
            have_waiting_resumes = true;
            break;
        }
    }
    if (wf_->network_available && !have_waiting_resumes) {
        return;
    }

    if (network_probe_in_flight_.exchange(true)) {
        return;
    }

    HWND hwnd = hwnd_;
    std::thread([this, hwnd]() {
        try {
            bool raw_online = probeNetworkAvailability();
            PostMessageW(hwnd, WM_NETWORK_RESULT, raw_online ? 1 : 0, 0);
        } catch (...) {
            appendRunLogEvent("network_probe_thread_exception", describeCurrentExceptionLocal());
        }
    }).detach();
}
