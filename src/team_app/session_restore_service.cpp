#include "session_restore_service.h"

#include "app_window_followup_internal.h"
#include "local_environment_note.h"
#include "task_project_path.h"
#include "team_prompt_builder.h"

#include <algorithm>
#include <fstream>
#include <set>

#include "platform_utils.h"
#include "team_types.h"

using json = nlohmann::json;

namespace team_app {

namespace {

constexpr char kRestoreStateFileName[] = "session_restore.json";
// The recent menu is intentionally bounded, but archived restore snapshots are
// durable and should remain addressable by session id even after they fall out
// of the recent index.
constexpr size_t kMaxRecentRestoreSessions = 20;
constexpr std::string_view kRepairableSidecarKeys[] = {
    "summary_payload",
    "runtime_liveness_payload",
    "ui_state_payload",
    "pending_resumes_payload",
    "chat_lines",
    "tree_agents",
    "processes",
};

std::string utf8PathString(const std::filesystem::path& path) {
    const std::u8string value = path.u8string();
    return std::string(value.begin(), value.end());
}

json sanitizeJsonForDump(const json& value);
std::optional<json> readJsonFile(const std::filesystem::path& path);
bool isNonIdlePhaseLabel(std::string_view value);
void mergeRuntimeLivenessPayload(json& payload, const json& runtime_liveness_payload);

bool hasRestorableQueuedTasks(const json& session_state) {
    return session_state.contains("queued_tasks") &&
           session_state["queued_tasks"].is_array() &&
           !session_state["queued_tasks"].empty();
}

bool isRestorableRuntimeSessionState(const json& session_state) {
    return (session_state.contains("current_run_task") &&
            session_state["current_run_task"].is_object()) ||
           (session_state.contains("failed_run") &&
           session_state["failed_run"].is_object()) ||
           hasRestorableQueuedTasks(session_state);
}

std::string projectPathKey(std::string_view raw_path) {
    const std::string trimmed = trimCopy(std::string(raw_path));
    if (trimmed.empty()) {
        return {};
    }
    return normalizedPathKeyPortable(std::filesystem::path(trimmed));
}

bool matchesRestoreProject(std::string_view restore_project_key,
                           std::string_view candidate_path) {
    const std::string candidate_key = projectPathKey(candidate_path);
    return candidate_key.empty() || candidate_key == restore_project_key;
}

std::string inferProjectPathFromPrompt(const json& prompt_holder) {
    if (!prompt_holder.is_object()) {
        return {};
    }
    return inferTaskProjectPath(prompt_holder.value("prompt", std::string{}));
}

bool pendingResumeBelongsToRestoreProject(const json& resume_state,
                                          std::string_view restore_project_key) {
    if (restore_project_key.empty()) {
        return true;
    }
    const std::string inferred = inferTaskProjectPath(
        resume_state.value("prompt", std::string{}));
    return inferred.empty() || projectPathKey(inferred) == restore_project_key;
}

bool runtimeSessionBelongsToRestoreProject(const json& session_state,
                                           std::string_view restore_project_key) {
    if (restore_project_key.empty()) {
        return true;
    }
    if (session_state.is_object()) {
        if (!matchesRestoreProject(
                restore_project_key,
                session_state.value("working_directory", std::string{}))) {
            return false;
        }
        if (session_state.contains("launch_profile") && session_state["launch_profile"].is_object()) {
            if (!matchesRestoreProject(
                    restore_project_key,
                    session_state["launch_profile"].value("cwd", std::string{}))) {
                return false;
            }
        }
        for (const char* key : {"current_run_task", "failed_run"}) {
            if (session_state.contains(key) && session_state[key].is_object()) {
                const std::string inferred = inferProjectPathFromPrompt(session_state[key]);
                if (!inferred.empty() && projectPathKey(inferred) != restore_project_key) {
                    return false;
                }
            }
        }
        if (session_state.contains("queued_tasks") && session_state["queued_tasks"].is_array()) {
            for (const auto& queued : session_state["queued_tasks"]) {
                const std::string inferred = inferProjectPathFromPrompt(queued);
                if (!inferred.empty() && projectPathKey(inferred) != restore_project_key) {
                    return false;
                }
            }
        }
    }
    return true;
}

std::string compactSessionIdDisplay(const std::string& session_id) {
    const std::string trimmed = trimCopy(session_id);
    if (trimmed.empty()) {
        return {};
    }

    std::vector<std::string> tokens;
    std::string current;
    for (char ch : trimmed) {
        if (ch == '_') {
            if (!current.empty()) {
                tokens.push_back(current);
                current.clear();
            }
            continue;
        }
        current.push_back(ch);
    }
    if (!current.empty()) {
        tokens.push_back(current);
    }
    if (tokens.empty()) {
        return trimmed;
    }

    auto is_digits = [](std::string_view value) {
        return !value.empty() &&
            std::all_of(value.begin(), value.end(),
                [](char ch) { return ch >= '0' && ch <= '9'; });
    };

    const bool has_trailing_date_time =
        tokens.size() >= 2 &&
        tokens.back().size() == 6 &&
        tokens[tokens.size() - 2].size() == 8 &&
        is_digits(tokens.back()) &&
        is_digits(tokens[tokens.size() - 2]);

    size_t search_end = has_trailing_date_time ? tokens.size() - 2 : tokens.size();
    for (size_t i = search_end; i > 0; --i) {
        const std::string& token = tokens[i - 1];
        if (is_digits(token)) {
            return token;
        }
    }

    if (has_trailing_date_time) {
        return tokens[tokens.size() - 2] + "_" + tokens.back();
    }
    return tokens.back();
}

std::string restoredWorkerStatusFor(const TeamWorkflowState& wf, const std::string& worker_id) {
    if (wf.pending_agent_resumes.contains(worker_id)) {
        return "paused";
    }
    if (wf.worker_finished.contains(worker_id) && wf.worker_finished.at(worker_id)) {
        return "done";
    }
    if (const TreeAgent* existing = findTreeAgent(wf.tree_agents, worker_id)) {
        if (!trimCopy(existing->status).empty()) {
            return existing->status;
        }
    }
    for (const auto& [workstream_id, workstream] : wf.workstreams) {
        (void)workstream_id;
        if (workstream.agent_id != worker_id) {
            continue;
        }
        const std::string meta_status = toLowerCopy(trimCopy(workstream.meta.status));
        if (workstream.accepted || meta_status == "approved" || meta_status == "done") {
            return "done";
        }
        if (meta_status == "working" || meta_status == "running" || meta_status == "in_progress") {
            return "working";
        }
    }
    for (const auto& [task_id, task] : wf.task_nodes) {
        (void)task_id;
        if (task.agent_id != worker_id) {
            continue;
        }
        const std::string meta_status = toLowerCopy(trimCopy(task.meta.status));
        if (meta_status == "approved" || meta_status == "done" || meta_status == "complete") {
            return "done";
        }
        if (meta_status == "working" || meta_status == "running" || meta_status == "in_progress") {
            return "working";
        }
    }
    return "waiting";
}

std::vector<std::string> restoredPlannedWorkerIds(const TeamWorkflowState& wf) {
    std::vector<std::string> worker_ids;
    std::set<std::string> seen;
    auto append = [&](const std::string& worker_id) {
        if (!isPrimaryWorkerId(worker_id)) {
            return;
        }
        if (seen.insert(worker_id).second) {
            worker_ids.push_back(worker_id);
        }
    };

    if (wf.active_plan_draft.has_value()) {
        for (const auto& workstream_id : wf.active_plan_draft->workstream_ids) {
            auto it = wf.workstreams.find(workstream_id);
            if (it != wf.workstreams.end()) {
                append(it->second.agent_id);
            }
        }
    }
    for (const auto& [workstream_id, workstream] : wf.workstreams) {
        (void)workstream_id;
        append(workstream.agent_id);
    }
    for (const auto& [task_id, task] : wf.task_nodes) {
        (void)task_id;
        append(task.agent_id);
    }

    if (worker_ids.empty() && wf.active_plan_draft.has_value() &&
        wf.active_plan_draft->worker_count > 0) {
        worker_ids = workerIdsForCount(wf.active_plan_draft->worker_count);
    }
    return worker_ids;
}

void repairRestoredPlannedWorkersInTree(TeamWorkflowState& wf) {
    if (wf.run_mode != TeamRunMode::Full) {
        return;
    }

    const std::vector<std::string> worker_ids = restoredPlannedWorkerIds(wf);
    if (worker_ids.empty()) {
        return;
    }

    TreeAgent* erasmus = findTreeAgentMutable(wf.tree_agents, "erasmus");
    if (erasmus == nullptr) {
        TreeAgent leader;
        leader.id = "erasmus";
        leader.label = L"Erasmus";
        leader.role = "leader";
        leader.status = "waiting";
        wf.tree_agents.push_back(std::move(leader));
        erasmus = findTreeAgentMutable(wf.tree_agents, "erasmus");
    }
    if (erasmus == nullptr) {
        return;
    }

    std::vector<TreeAgent> synced_children;
    synced_children.reserve(worker_ids.size());
    for (const auto& worker_id : worker_ids) {
        TreeAgent worker;
        worker.id = worker_id;
        const std::string label_utf8 = displayNameForAgentIdUtf8(worker_id);
        worker.label.assign(label_utf8.begin(), label_utf8.end());
        worker.role = "worker";
        worker.status = restoredWorkerStatusFor(wf, worker_id);
        synced_children.push_back(std::move(worker));
    }
    erasmus->children = std::move(synced_children);

    wf.tree_agents.erase(
        std::remove_if(
            wf.tree_agents.begin(),
            wf.tree_agents.end(),
            [](const TreeAgent& agent) { return isPrimaryWorkerId(agent.id); }),
        wf.tree_agents.end());
}

enum class RestoredPlanGateTurn {
    None,
    ErasmusPlanning,
    FenrusReview,
};

RestoredPlanGateTurn restoredPlanGateTurn(const TeamWorkflowState& wf) {
    if (wf.run_mode != TeamRunMode::Full) {
        return RestoredPlanGateTurn::None;
    }
    if (auto it = wf.pending_agent_resumes.find("erasmus");
        it != wf.pending_agent_resumes.end()) {
        const std::string tag = toLowerCopy(trimCopy(it->second.tag));
        if (startsWith(tag, "erasmus-plan") ||
            startsWith(tag, "plan-repair") ||
            startsWith(tag, "erasmus-adjust")) {
            return RestoredPlanGateTurn::ErasmusPlanning;
        }
    }
    if (auto it = wf.pending_agent_resumes.find("fenrus");
        it != wf.pending_agent_resumes.end()) {
        const std::string tag = toLowerCopy(trimCopy(it->second.tag));
        if (startsWith(tag, "fenrus-review")) {
            return RestoredPlanGateTurn::FenrusReview;
        }
    }
    return RestoredPlanGateTurn::None;
}

void normalizeRestoredPlanningGateState(TeamWorkflowState& wf) {
    if (wf.run_mode != TeamRunMode::Full) {
        return;
    }
    const bool pending_plan_review =
        wf.plan_review_pending ||
        (wf.active_plan_draft.has_value() &&
         toLowerCopy(trimCopy(wf.active_plan_draft->meta.status)) == "pending_review");
    if (!pending_plan_review || wf.workers_launched) {
        return;
    }

    const RestoredPlanGateTurn gate_turn = restoredPlanGateTurn(wf);
    const bool has_pending_leader_resume =
        wf.pending_agent_resumes.contains("erasmus") ||
        wf.pending_agent_resumes.contains("fenrus");
    if (gate_turn == RestoredPlanGateTurn::None &&
        !has_pending_leader_resume &&
        wf.phase != Phase::Planning &&
        wf.phase != Phase::Execution) {
        return;
    }

    wf.phase = Phase::Planning;
    wf.oversight_round = 0;
    wf.workers_done = 0;
    wf.workers_errored = 0;
    wf.synthesis_result.clear();
    wf.validation_result.clear();

    if (TreeAgent* erasmus = findTreeAgentMutable(wf.tree_agents, "erasmus")) {
        if (gate_turn == RestoredPlanGateTurn::ErasmusPlanning) {
            erasmus->status = "paused";
        } else if (gate_turn == RestoredPlanGateTurn::FenrusReview) {
            erasmus->status = "awaiting_review";
        } else {
            erasmus->status = "planning";
        }
    }
    if (TreeAgent* fenrus = findTreeAgentMutable(wf.tree_agents, "fenrus")) {
        fenrus->status =
            gate_turn == RestoredPlanGateTurn::FenrusReview ? "reviewing" : "waiting";
    }
}

std::string classifyPersistedShutdownState(std::string state,
                                           bool shutdown_snapshot,
                                           unsigned int session_pid) {
    state = toLowerCopy(trimCopy(std::move(state)));
    if (shutdown_snapshot || state == "clean") {
        return "clean";
    }
    if (state == "abrupt") {
        return "abrupt";
    }
    if (state.empty() || state == "running") {
        return isProcessRunningPortable(session_pid) ? "running" : "abrupt";
    }
    return state;
}

std::filesystem::path defaultRunArtifactRoot() {
    return defaultRunArtifactRootPortable();
}

std::filesystem::path sharedRecentSessionIndexPath() {
    return defaultRunArtifactRoot() / "recent_sessions.json";
}

std::string safeRestoreArchiveComponent(std::string value) {
    value = trimCopy(std::move(value));
    if (value.empty()) {
        return "session";
    }
    for (char& ch : value) {
        const bool ok =
            (ch >= 'a' && ch <= 'z') ||
            (ch >= 'A' && ch <= 'Z') ||
            (ch >= '0' && ch <= '9') ||
            ch == '-' || ch == '_';
        if (!ok) {
            ch = '_';
        }
    }
    while (!value.empty() && value.back() == '_') {
        value.pop_back();
    }
    while (!value.empty() && value.front() == '_') {
        value.erase(value.begin());
    }
    if (value.empty()) {
        return "session";
    }
    if (value.size() > 96) {
        value.resize(96);
    }
    return value;
}

std::filesystem::path archivedRestoreRunDirForSession(const std::string& session_id) {
    return defaultRunArtifactRoot() /
           std::filesystem::u8path("session_" + safeRestoreArchiveComponent(session_id));
}

std::filesystem::path archivedRestoreStatePathForSession(const std::string& session_id) {
    return archivedRestoreRunDirForSession(session_id) / kRestoreStateFileName;
}

std::filesystem::path restoreSidecarPath(const std::filesystem::path& restore_state_path,
                                         std::string_view name) {
    const std::string stem = restore_state_path.stem().string();
    return restore_state_path.parent_path() /
           std::filesystem::u8path(stem + "." + std::string(name) + ".json");
}

std::optional<json> loadNamedRestoreSidecar(const std::filesystem::path& restore_state_path,
                                            const json* payload_sidecars,
                                            std::string_view key) {
    if (!payload_sidecars || !payload_sidecars->is_object()) {
        return std::nullopt;
    }
    auto it = payload_sidecars->find(std::string(key));
    if (it == payload_sidecars->end() || !it->is_object()) {
        return std::nullopt;
    }
    const std::string default_sidecar_path =
        wideToUtf8Portable(restoreSidecarPath(restore_state_path, key).wstring());
    const std::filesystem::path sidecar_path =
        std::filesystem::u8path(it->value("path", default_sidecar_path));
    return readJsonFile(sidecar_path);
}

void removeIfExists(const std::filesystem::path& path) {
    if (path.empty()) {
        return;
    }
    std::error_code ec;
    std::filesystem::remove(path, ec);
}

bool writeTextAtomicIfChanged(const std::filesystem::path& path, const std::string& serialized) {
    if (path.empty()) {
        return false;
    }
    {
        std::ifstream existing(path, std::ios::binary);
        if (existing) {
            const std::string current(
                (std::istreambuf_iterator<char>(existing)),
                std::istreambuf_iterator<char>());
            if (current == serialized) {
                return false;
            }
        }
    }
    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    auto tmp = path;
    tmp += ".tmp";
    {
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        out << serialized;
    }
    std::filesystem::rename(tmp, path, ec);
    if (ec) {
        std::filesystem::remove(path, ec);
        ec.clear();
        std::filesystem::rename(tmp, path, ec);
    }
    return true;
}

bool writeJsonAtomic(const std::filesystem::path& path,
                     const json& payload,
                     int indent = 2) {
    if (path.empty()) {
        return false;
    }
    const std::string serialized = sanitizeJsonForDump(payload).dump(indent);
    return writeTextAtomicIfChanged(path, serialized);
}

std::optional<json> readJsonFile(const std::filesystem::path& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        return std::nullopt;
    }
    try {
        return json::parse(
            std::string((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>()));
    } catch (...) {
        return std::nullopt;
    }
}

std::vector<std::filesystem::path> recentSessionDiscoveryRoots() {
    std::vector<std::filesystem::path> roots;
    roots.push_back(defaultRunArtifactRoot());
    std::error_code ec;
    if (const char* automation_prefix = std::getenv("WIZARD_TEAM_APP_AUTOMATION_PREFIX")) {
        if (!trimCopy(std::string(automation_prefix)).empty()) {
            roots.push_back(std::filesystem::temp_directory_path(ec) / "wizard_team_app_tests");
        }
    }
    roots.push_back(std::filesystem::temp_directory_path(ec) / "wizard_team_app" / "runs");

    std::vector<std::filesystem::path> unique;
    std::set<std::string> seen;
    for (const auto& root : roots) {
        if (root.empty()) {
            continue;
        }
        if (seen.insert(normalizedPathKeyPortable(root)).second) {
            unique.push_back(root);
        }
    }
    return unique;
}

json sanitizeJsonForDump(const json& value) {
    if (value.is_string()) {
        return sanitizeUtf8(value.get<std::string>());
    }
    if (value.is_array()) {
        json sanitized = json::array();
        for (const auto& item : value) {
            sanitized.push_back(sanitizeJsonForDump(item));
        }
        return sanitized;
    }
    if (value.is_object()) {
        json sanitized = json::object();
        for (auto it = value.begin(); it != value.end(); ++it) {
            sanitized[sanitizeUtf8(it.key())] = sanitizeJsonForDump(it.value());
        }
        return sanitized;
    }
    return value;
}

void attachSidecarRef(json& sidecars,
                      std::string_view key,
                      const std::filesystem::path& path,
                      const json& payload) {
    sidecars[std::string(key)] = json{
        {"path", utf8PathString(path)},
        {"items", payload.is_array() ? payload.size() : 0},
        {"bytes", sanitizeJsonForDump(payload).dump().size()},
    };
}

bool repairMissingRestoreMainFile(const std::filesystem::path& state_path,
                                  const RecentRestoreEntry* fallback_entry) {
    if (state_path.empty()) {
        return false;
    }
    std::error_code ec;
    if (std::filesystem::exists(state_path, ec)) {
        return true;
    }

    json repaired = json::object();
    json payload_sidecars = json::object();
    bool found_sidecar = false;
    for (const auto& key : kRepairableSidecarKeys) {
        const auto sidecar_path = restoreSidecarPath(state_path, key);
        if (!std::filesystem::exists(sidecar_path, ec)) {
            continue;
        }
        found_sidecar = true;
        if (auto payload = readJsonFile(sidecar_path)) {
            attachSidecarRef(payload_sidecars, key, sidecar_path, *payload);
            if ((key == "summary_payload" ||
                 key == "ui_state_payload" ||
                 key == "pending_resumes_payload") &&
                payload->is_object()) {
                for (auto it = payload->begin(); it != payload->end(); ++it) {
                    repaired[it.key()] = it.value();
                }
            } else if (key == "runtime_liveness_payload") {
                mergeRuntimeLivenessPayload(repaired, *payload);
            }
        } else {
            payload_sidecars[std::string(key)] = json{
                {"path", utf8PathString(sidecar_path)},
                {"items", 0},
                {"bytes", 0},
            };
        }
    }
    if (!found_sidecar) {
        return false;
    }

    repaired["session_id"] = fallback_entry ? fallback_entry->session_id : std::string{};
    repaired["session_title"] = fallback_entry ? fallback_entry->session_title : std::string{};
    repaired["current_task"] = fallback_entry ? fallback_entry->task_excerpt : std::string{};
    repaired["target_project_path"] = fallback_entry ? fallback_entry->project_path : std::string{};
    repaired["phase"] = fallback_entry ? fallback_entry->phase : std::string{};
    repaired["saved_at"] = fallback_entry ? fallback_entry->saved_at : std::string{};
    repaired["session_pid"] =
        fallback_entry ? fallback_entry->session_pid : static_cast<unsigned int>(0);
    repaired["shutdown_state"] =
        fallback_entry ? fallback_entry->shutdown_state : std::string{};
    repaired["run_artifact_dir"] = fallback_entry && !fallback_entry->run_dir.empty()
        ? utf8PathString(fallback_entry->run_dir)
        : utf8PathString(state_path.parent_path());
    if (fallback_entry && !fallback_entry->phase.empty() &&
        !isNonIdlePhaseLabel(repaired.value("phase", std::string{}))) {
        repaired["phase"] = fallback_entry->phase;
    }
    repaired["payload_sidecars"] = std::move(payload_sidecars);
    return writeJsonAtomic(state_path, repaired, 2);
}

json chatLineToJson(const ChatLine& line) {
    return json{{"sender", sanitizeUtf8(wideToUtf8Portable(line.sender))},
                {"text", sanitizeUtf8(wideToUtf8Portable(line.text))},
                {"color", static_cast<unsigned int>(line.color)},
                {"plan_related", line.plan_related}};
}

ChatLine chatLineFromJson(const json& payload) {
    return ChatLine{
        utf8ToWidePortable(payload.value("sender", std::string{})),
        utf8ToWidePortable(payload.value("text", std::string{})),
        payload.value("color", 0u),
        payload.value("plan_related", false),
    };
}

json treeAgentToJson(const TreeAgent& agent) {
    json children = json::array();
    for (const auto& child : agent.children) {
        children.push_back(treeAgentToJson(child));
    }
    return json{{"id", sanitizeUtf8(agent.id)},
                {"label", sanitizeUtf8(wideToUtf8Portable(agent.label))},
                {"role", sanitizeUtf8(agent.role)},
                {"status", sanitizeUtf8(agent.status)},
                {"children", std::move(children)}};
}

TreeAgent treeAgentFromJson(const json& payload) {
    TreeAgent agent;
    agent.id = payload.value("id", std::string{});
    agent.label = utf8ToWidePortable(payload.value("label", std::string{}));
    agent.role = payload.value("role", std::string{});
    agent.status = payload.value("status", std::string{});
    if (payload.contains("children") && payload["children"].is_array()) {
        for (const auto& child : payload["children"]) {
            agent.children.push_back(treeAgentFromJson(child));
        }
    }
    return agent;
}

json agentContextContractToJson(const AgentContextContract& contract) {
    return json{
        {"context_area", sanitizeUtf8(contract.context_area)},
        {"do_not_inspect", sanitizeUtf8(contract.do_not_inspect)},
        {"first_reads", sanitizeUtf8(contract.first_reads)},
        {"tool_hints", sanitizeUtf8(contract.tool_hints)},
        {"token_tip", sanitizeUtf8(contract.token_tip)},
        {"verification", sanitizeUtf8(contract.verification)},
        {"tool_idea", sanitizeUtf8(contract.tool_idea)},
    };
}

AgentContextContract agentContextContractFromJson(const json& payload) {
    AgentContextContract contract;
    contract.context_area = payload.value("context_area", std::string{});
    contract.do_not_inspect = payload.value("do_not_inspect", std::string{});
    contract.first_reads = payload.value("first_reads", std::string{});
    contract.tool_hints = payload.value("tool_hints", std::string{});
    contract.token_tip = payload.value("token_tip", std::string{});
    contract.verification = payload.value("verification", std::string{});
    contract.tool_idea = payload.value("tool_idea", std::string{});
    return contract;
}

json laneStateSnapshotToJson(const WorkerSubplanState::LaneStateSnapshot& lane_state) {
    json dependencies = json::array();
    for (const auto& dependency : lane_state.dependencies) {
        dependencies.push_back(sanitizeUtf8(dependency));
    }
    return json{
        {"goal", sanitizeUtf8(lane_state.goal)},
        {"owned_scope", sanitizeUtf8(lane_state.owned_scope)},
        {"dependencies", std::move(dependencies)},
        {"verification_target", sanitizeUtf8(lane_state.verification_target)},
        {"strongest_evidence", sanitizeUtf8(lane_state.strongest_evidence)},
        {"open_blocker", sanitizeUtf8(lane_state.open_blocker)},
        {"current_round", lane_state.current_round},
        {"round_objective", sanitizeUtf8(lane_state.round_objective)},
        {"convergence_status", sanitizeUtf8(lane_state.convergence_status)},
        {"context_contract", agentContextContractToJson(lane_state.context_contract)},
    };
}

WorkerSubplanState::LaneStateSnapshot laneStateSnapshotFromJson(const json& payload) {
    WorkerSubplanState::LaneStateSnapshot lane_state;
    lane_state.goal = payload.value("goal", std::string{});
    lane_state.owned_scope = payload.value("owned_scope", std::string{});
    if (payload.contains("dependencies") && payload["dependencies"].is_array()) {
        for (const auto& item : payload["dependencies"]) {
            if (item.is_string()) {
                lane_state.dependencies.push_back(item.get<std::string>());
            }
        }
    }
    lane_state.verification_target = payload.value("verification_target", std::string{});
    lane_state.strongest_evidence = payload.value("strongest_evidence", std::string{});
    lane_state.open_blocker = payload.value("open_blocker", std::string{});
    lane_state.current_round = payload.value("current_round", 1);
    lane_state.round_objective = payload.value("round_objective", std::string{});
    lane_state.convergence_status = payload.value("convergence_status", std::string{"needs_rework"});
    if (payload.contains("context_contract") && payload["context_contract"].is_object()) {
        lane_state.context_contract = agentContextContractFromJson(payload["context_contract"]);
    }
    return lane_state;
}

json workerSubplanStateToJson(const WorkerSubplanState& state) {
    return json{{"assignment", sanitizeUtf8(state.assignment)},
                {"plan", sanitizeUtf8(state.plan)},
                {"erasmus_review", sanitizeUtf8(state.erasmus_review)},
                {"fenrus_review", sanitizeUtf8(state.fenrus_review)},
                {"lane_state", laneStateSnapshotToJson(state.lane_state)},
                {"review_round", state.review_round},
                {"active_review_round", state.active_review_round},
                {"planned_subworker_count", state.planned_subworker_count},
                {"erasmus_review_complete", state.erasmus_review_complete},
                {"fenrus_review_complete", state.fenrus_review_complete},
                {"erasmus_wants_revision", state.erasmus_wants_revision},
                {"fenrus_wants_revision", state.fenrus_wants_revision},
                {"execute_directly", state.execute_directly},
                {"subworkers_launched", state.subworkers_launched},
                {"synthesis_started", state.synthesis_started}};
}

WorkerSubplanState workerSubplanStateFromJson(const json& payload) {
    WorkerSubplanState state;
    state.assignment = payload.value("assignment", std::string{});
    state.plan = payload.value("plan", std::string{});
    state.erasmus_review = payload.value("erasmus_review", std::string{});
    state.fenrus_review = payload.value("fenrus_review", std::string{});
    if (payload.contains("lane_state") && payload["lane_state"].is_object()) {
        state.lane_state = laneStateSnapshotFromJson(payload["lane_state"]);
    }
    state.review_round = payload.value("review_round", 0);
    state.active_review_round = payload.value("active_review_round", 0);
    state.planned_subworker_count = payload.value("planned_subworker_count", kWorkerCount);
    state.erasmus_review_complete = payload.value("erasmus_review_complete", false);
    state.fenrus_review_complete = payload.value("fenrus_review_complete", false);
    state.erasmus_wants_revision = payload.value("erasmus_wants_revision", false);
    state.fenrus_wants_revision = payload.value("fenrus_wants_revision", false);
    state.execute_directly = payload.value("execute_directly", false);
    state.subworkers_launched = payload.value("subworkers_launched", false);
    state.synthesis_started = payload.value("synthesis_started", false);
    return state;
}

json completionReviewStateToJson(const CompletionReviewState& state) {
    return json{{"primary_reviewer", sanitizeUtf8(state.primary_reviewer)},
                {"secondary_reviewer", sanitizeUtf8(state.secondary_reviewer)},
                {"primary_review", sanitizeUtf8(state.primary_review)},
                {"secondary_review", sanitizeUtf8(state.secondary_review)},
                {"review_round", state.review_round},
                {"active_review_round", state.active_review_round},
                {"primary_review_complete", state.primary_review_complete},
                {"secondary_review_complete", state.secondary_review_complete},
                {"primary_wants_revision", state.primary_wants_revision},
                {"secondary_wants_revision", state.secondary_wants_revision}};
}

CompletionReviewState completionReviewStateFromJson(const json& payload) {
    CompletionReviewState state;
    state.primary_reviewer = payload.value("primary_reviewer", std::string{});
    state.secondary_reviewer = payload.value("secondary_reviewer", std::string{});
    state.primary_review = payload.value("primary_review", std::string{});
    state.secondary_review = payload.value("secondary_review", std::string{});
    state.review_round = payload.value("review_round", 0);
    state.active_review_round = payload.value("active_review_round", 0);
    state.primary_review_complete = payload.value("primary_review_complete", false);
    state.secondary_review_complete = payload.value("secondary_review_complete", false);
    state.primary_wants_revision = payload.value("primary_wants_revision", false);
    state.secondary_wants_revision = payload.value("secondary_wants_revision", false);
    return state;
}

json workflowObjectMetaToJson(const WorkflowObjectMeta& meta) {
    return json{
        {"owner", sanitizeUtf8(meta.owner)},
        {"status", sanitizeUtf8(meta.status)},
        {"dependencies", meta.dependencies},
        {"blockers", meta.blockers},
        {"created_tick", meta.created_tick},
        {"updated_tick", meta.updated_tick},
        {"source_prompt", sanitizeUtf8(meta.source_prompt)},
        {"source_phase", sanitizeUtf8(meta.source_phase)},
        {"approval_policy", sanitizeUtf8(meta.approval_policy)},
        {"retry_policy", sanitizeUtf8(meta.retry_policy)},
        {"latest_rationale", sanitizeUtf8(meta.latest_rationale)},
        {"latest_reviewer_note", sanitizeUtf8(meta.latest_reviewer_note)},
    };
}

WorkflowObjectMeta workflowObjectMetaFromJson(const json& payload) {
    WorkflowObjectMeta meta;
    meta.owner = payload.value("owner", std::string{});
    meta.status = payload.value("status", std::string{"idle"});
    if (payload.contains("dependencies") && payload["dependencies"].is_array()) {
        for (const auto& item : payload["dependencies"]) {
            if (item.is_string()) {
                meta.dependencies.push_back(item.get<std::string>());
            }
        }
    }
    if (payload.contains("blockers") && payload["blockers"].is_array()) {
        for (const auto& item : payload["blockers"]) {
            if (item.is_string()) {
                meta.blockers.push_back(item.get<std::string>());
            }
        }
    }
    meta.created_tick = payload.value("created_tick", 0ULL);
    meta.updated_tick = payload.value("updated_tick", 0ULL);
    meta.source_prompt = payload.value("source_prompt", std::string{});
    meta.source_phase = payload.value("source_phase", std::string{});
    meta.approval_policy = payload.value("approval_policy", std::string{});
    meta.retry_policy = payload.value("retry_policy", std::string{});
    meta.latest_rationale = payload.value("latest_rationale", std::string{});
    meta.latest_reviewer_note = payload.value("latest_reviewer_note", std::string{});
    return meta;
}

json planDraftToJson(const PlanDraft& plan) {
    return json{
        {"id", sanitizeUtf8(plan.id)},
        {"meta", workflowObjectMetaToJson(plan.meta)},
        {"worker_count", plan.worker_count},
        {"workstream_ids", plan.workstream_ids},
        {"plan_text", sanitizeUtf8(plan.plan_text)},
        {"review_gate_id", sanitizeUtf8(plan.review_gate_id)},
        {"approved", plan.approved},
    };
}

PlanDraft planDraftFromJson(const json& payload) {
    PlanDraft plan;
    plan.id = payload.value("id", std::string{});
    if (payload.contains("meta") && payload["meta"].is_object()) {
        plan.meta = workflowObjectMetaFromJson(payload["meta"]);
    }
    plan.worker_count = payload.value("worker_count", 0);
    if (payload.contains("workstream_ids") && payload["workstream_ids"].is_array()) {
        for (const auto& item : payload["workstream_ids"]) {
            if (item.is_string()) {
                plan.workstream_ids.push_back(item.get<std::string>());
            }
        }
    }
    plan.plan_text = payload.value("plan_text", std::string{});
    plan.review_gate_id = payload.value("review_gate_id", std::string{});
    plan.approved = payload.value("approved", false);
    return plan;
}

json workstreamToJson(const Workstream& workstream) {
    return json{
        {"id", sanitizeUtf8(workstream.id)},
        {"meta", workflowObjectMetaToJson(workstream.meta)},
        {"agent_id", sanitizeUtf8(workstream.agent_id)},
        {"assignment", sanitizeUtf8(workstream.assignment)},
        {"execution_contract", sanitizeUtf8(workstream.execution_contract)},
        {"lane_state", laneStateSnapshotToJson(workstream.lane_state)},
        {"task_node_ids", workstream.task_node_ids},
        {"review_gate_id", sanitizeUtf8(workstream.review_gate_id)},
        {"ready_to_schedule", workstream.ready_to_schedule},
        {"branch_frozen", workstream.branch_frozen},
        {"accepted", workstream.accepted},
    };
}

Workstream workstreamFromJson(const json& payload) {
    Workstream workstream;
    workstream.id = payload.value("id", std::string{});
    if (payload.contains("meta") && payload["meta"].is_object()) {
        workstream.meta = workflowObjectMetaFromJson(payload["meta"]);
    }
    workstream.agent_id = payload.value("agent_id", std::string{});
    workstream.assignment = payload.value("assignment", std::string{});
    workstream.execution_contract = payload.value("execution_contract", std::string{});
    if (payload.contains("lane_state") && payload["lane_state"].is_object()) {
        workstream.lane_state = laneStateSnapshotFromJson(payload["lane_state"]);
    }
    if (payload.contains("task_node_ids") && payload["task_node_ids"].is_array()) {
        for (const auto& item : payload["task_node_ids"]) {
            if (item.is_string()) {
                workstream.task_node_ids.push_back(item.get<std::string>());
            }
        }
    }
    workstream.review_gate_id = payload.value("review_gate_id", std::string{});
    workstream.ready_to_schedule = payload.value("ready_to_schedule", false);
    workstream.branch_frozen = payload.value("branch_frozen", false);
    workstream.accepted = payload.value("accepted", false);
    return workstream;
}

json taskNodeToJson(const TaskNode& task) {
    return json{
        {"id", sanitizeUtf8(task.id)},
        {"meta", workflowObjectMetaToJson(task.meta)},
        {"agent_id", sanitizeUtf8(task.agent_id)},
        {"parent_workstream_id", sanitizeUtf8(task.parent_workstream_id)},
        {"parent_task_id", sanitizeUtf8(task.parent_task_id)},
        {"instruction", sanitizeUtf8(task.instruction)},
        {"execution_mode", sanitizeUtf8(task.execution_mode)},
        {"result", sanitizeUtf8(task.result)},
        {"review_gate_id", sanitizeUtf8(task.review_gate_id)},
        {"helper_requested", task.helper_requested},
        {"optional", task.optional},
    };
}

TaskNode taskNodeFromJson(const json& payload) {
    TaskNode task;
    task.id = payload.value("id", std::string{});
    if (payload.contains("meta") && payload["meta"].is_object()) {
        task.meta = workflowObjectMetaFromJson(payload["meta"]);
    }
    task.agent_id = payload.value("agent_id", std::string{});
    task.parent_workstream_id = payload.value("parent_workstream_id", std::string{});
    task.parent_task_id = payload.value("parent_task_id", std::string{});
    task.instruction = payload.value("instruction", std::string{});
    task.execution_mode = payload.value("execution_mode", std::string{});
    task.result = payload.value("result", std::string{});
    task.review_gate_id = payload.value("review_gate_id", std::string{});
    task.helper_requested = payload.value("helper_requested", false);
    task.optional = payload.value("optional", false);
    return task;
}

json reviewGateToJson(const ReviewGate& gate) {
    return json{
        {"id", sanitizeUtf8(gate.id)},
        {"meta", workflowObjectMetaToJson(gate.meta)},
        {"scope_id", sanitizeUtf8(gate.scope_id)},
        {"requested_by", sanitizeUtf8(gate.requested_by)},
        {"blocking_reviewer", sanitizeUtf8(gate.blocking_reviewer)},
        {"stage", sanitizeUtf8(gate.stage)},
        {"decision", sanitizeUtf8(gate.decision)},
        {"decision_reason", sanitizeUtf8(gate.decision_reason)},
        {"review_round", gate.review_round},
        {"active", gate.active},
        {"decision_complete", gate.decision_complete},
        {"latest_review_text", sanitizeUtf8(gate.latest_review_text)},
    };
}

ReviewGate reviewGateFromJson(const json& payload) {
    ReviewGate gate;
    gate.id = payload.value("id", std::string{});
    if (payload.contains("meta") && payload["meta"].is_object()) {
        gate.meta = workflowObjectMetaFromJson(payload["meta"]);
    }
    gate.scope_id = payload.value("scope_id", std::string{});
    gate.requested_by = payload.value("requested_by", std::string{});
    gate.blocking_reviewer = payload.value("blocking_reviewer", std::string{});
    gate.stage = payload.value("stage", std::string{});
    gate.decision = payload.value("decision", std::string{"pending"});
    gate.decision_reason = payload.value("decision_reason", std::string{});
    gate.review_round = payload.value("review_round", 0);
    gate.active = payload.value("active", false);
    gate.decision_complete = payload.value("decision_complete", false);
    gate.latest_review_text = payload.value("latest_review_text", std::string{});
    return gate;
}

json interventionToJson(const Intervention& intervention) {
    return json{
        {"id", sanitizeUtf8(intervention.id)},
        {"meta", workflowObjectMetaToJson(intervention.meta)},
        {"source", sanitizeUtf8(intervention.source)},
        {"target_scope_id", sanitizeUtf8(intervention.target_scope_id)},
        {"target_agent_id", sanitizeUtf8(intervention.target_agent_id)},
        {"type", sanitizeUtf8(intervention.type)},
        {"instruction", sanitizeUtf8(intervention.instruction)},
        {"status_detail", sanitizeUtf8(intervention.status_detail)},
        {"branch_frozen", intervention.branch_frozen},
        {"priority", intervention.priority},
        {"active", intervention.active},
    };
}

Intervention interventionFromJson(const json& payload) {
    Intervention intervention;
    intervention.id = payload.value("id", std::string{});
    if (payload.contains("meta") && payload["meta"].is_object()) {
        intervention.meta = workflowObjectMetaFromJson(payload["meta"]);
    }
    intervention.source = payload.value("source", std::string{});
    intervention.target_scope_id = payload.value("target_scope_id", std::string{});
    intervention.target_agent_id = payload.value("target_agent_id", std::string{});
    intervention.type = payload.value("type", std::string{});
    intervention.instruction = payload.value("instruction", std::string{});
    intervention.status_detail = payload.value("status_detail", std::string{});
    intervention.branch_frozen = payload.value("branch_frozen", false);
    intervention.priority = payload.value("priority", 0);
    intervention.active = payload.value("active", false);
    return intervention;
}

json followUpItemToJson(const FollowUpItem& item) {
    return json{
        {"id", sanitizeUtf8(item.id)},
        {"meta", workflowObjectMetaToJson(item.meta)},
        {"source", sanitizeUtf8(item.source)},
        {"mode", sanitizeUtf8(item.mode)},
        {"scope_kind", sanitizeUtf8(item.scope_kind)},
        {"scope_id", sanitizeUtf8(item.scope_id)},
        {"effect", sanitizeUtf8(item.effect)},
        {"target_owner", sanitizeUtf8(item.target_owner)},
        {"priority", item.priority},
        {"supersedes_current_work", item.supersedes_current_work},
        {"active", item.active},
        {"detail", sanitizeUtf8(item.detail)},
    };
}

FollowUpItem followUpItemFromJson(const json& payload) {
    FollowUpItem item;
    item.id = payload.value("id", std::string{});
    if (payload.contains("meta") && payload["meta"].is_object()) {
        item.meta = workflowObjectMetaFromJson(payload["meta"]);
    }
    item.source = payload.value("source", std::string{});
    item.mode = payload.value("mode", std::string{"none"});
    item.scope_kind = payload.value("scope_kind", std::string{"run"});
    item.scope_id = payload.value("scope_id", std::string{});
    item.effect = payload.value("effect", std::string{"clarify"});
    item.target_owner = payload.value("target_owner", std::string{});
    item.priority = payload.value("priority", 0);
    item.supersedes_current_work = payload.value("supersedes_current_work", false);
    item.active = payload.value("active", false);
    item.detail = payload.value("detail", std::string{});
    return item;
}

json runInspectionStateToJson(const RunInspectionState& state) {
    return json{
        {"last_snapshot_tick", state.last_snapshot_tick},
        {"last_scheduler_tick", state.last_scheduler_tick},
        {"last_control_plane_heartbeat_tick", state.last_control_plane_heartbeat_tick},
        {"snapshot_stale", state.snapshot_stale},
        {"active_intervention_id", sanitizeUtf8(state.active_intervention_id)},
        {"queued_follow_up_ids", state.queued_follow_up_ids},
        {"ready_workstream_ids", state.ready_workstream_ids},
        {"waiting_workstream_ids", state.waiting_workstream_ids},
        {"blocked_workstream_ids", state.blocked_workstream_ids},
        {"last_wait_reason", sanitizeUtf8(state.last_wait_reason)},
    };
}

RunInspectionState runInspectionStateFromJson(const json& payload) {
    RunInspectionState state;
    state.last_snapshot_tick = payload.value("last_snapshot_tick", 0ULL);
    state.last_scheduler_tick = payload.value("last_scheduler_tick", 0ULL);
    state.last_control_plane_heartbeat_tick =
        payload.value("last_control_plane_heartbeat_tick", 0ULL);
    state.snapshot_stale = payload.value("snapshot_stale", false);
    state.active_intervention_id = payload.value("active_intervention_id", std::string{});
    if (payload.contains("queued_follow_up_ids") && payload["queued_follow_up_ids"].is_array()) {
        for (const auto& item : payload["queued_follow_up_ids"]) {
            if (item.is_string()) {
                state.queued_follow_up_ids.push_back(item.get<std::string>());
            }
        }
    }
    if (payload.contains("ready_workstream_ids") && payload["ready_workstream_ids"].is_array()) {
        for (const auto& item : payload["ready_workstream_ids"]) {
            if (item.is_string()) {
                state.ready_workstream_ids.push_back(item.get<std::string>());
            }
        }
    }
    if (payload.contains("waiting_workstream_ids") && payload["waiting_workstream_ids"].is_array()) {
        for (const auto& item : payload["waiting_workstream_ids"]) {
            if (item.is_string()) {
                state.waiting_workstream_ids.push_back(item.get<std::string>());
            }
        }
    }
    if (payload.contains("blocked_workstream_ids") && payload["blocked_workstream_ids"].is_array()) {
        for (const auto& item : payload["blocked_workstream_ids"]) {
            if (item.is_string()) {
                state.blocked_workstream_ids.push_back(item.get<std::string>());
            }
        }
    }
    state.last_wait_reason = payload.value("last_wait_reason", std::string{});
    return state;
}

LaunchPreset launchPresetFromName(std::string value) {
    value = toLowerCopy(trimCopy(value));
    if (value == "claude-code") {
        return LaunchPreset::ClaudeCode;
    }
    if (value == "codex") {
        return LaunchPreset::Codex;
    }
    if (value == "claude" || value == "claude-legacy") {
        return LaunchPreset::ClaudeLegacy;
    }
    if (value == "custom" || value == "custom-legacy") {
        return LaunchPreset::CustomLegacy;
    }
    if (value == "gemini") {
        return LaunchPreset::Gemini;
    }
    return LaunchPreset::ClaudeCode;
}

std::string launchPresetNameLocal(LaunchPreset preset) {
    switch (preset) {
    case LaunchPreset::Codex:
        return "codex";
    case LaunchPreset::ClaudeLegacy:
        return "claude-legacy";
    case LaunchPreset::CustomLegacy:
        return "custom-legacy";
    case LaunchPreset::Gemini:
        return "gemini";
    case LaunchPreset::ClaudeCode:
    default:
        return "claude-code";
    }
}

Phase phaseFromLabel(std::string value) {
    value = toLowerCopy(trimCopy(std::move(value)));
    if (value == "planning") {
        return Phase::Planning;
    }
    if (value == "execution") {
        return Phase::Execution;
    }
    if (value == "synthesis") {
        return Phase::Synthesis;
    }
    if (value == "validation") {
        return Phase::Validation;
    }
    if (value == "complete") {
        return Phase::Complete;
    }
    return Phase::Idle;
}

bool isNonIdlePhaseLabel(std::string_view value) {
    return phaseFromLabel(std::string(value)) != Phase::Idle;
}

void mergeRuntimeLivenessPayload(json& payload, const json& runtime_liveness_payload) {
    if (!runtime_liveness_payload.is_object()) {
        return;
    }

    const std::string persisted_phase = payload.value("phase", std::string{});
    const bool preserve_persisted_phase =
        isNonIdlePhaseLabel(persisted_phase) &&
        !isNonIdlePhaseLabel(runtime_liveness_payload.value("phase", std::string{}));

    for (auto it = runtime_liveness_payload.begin(); it != runtime_liveness_payload.end(); ++it) {
        payload[it.key()] = it.value();
    }

    if (preserve_persisted_phase) {
        payload["phase"] = persisted_phase;
    }
}

LaunchProfile launchProfileFromJson(
    const json& payload,
    const std::function<LaunchProfile(const json&)>& parser) {
    if (parser) {
        return parser(payload);
    }
    return {};
}

std::string transportLabel(runtime::SessionTransport transport) {
    switch (transport) {
    case runtime::SessionTransport::StreamJson:
        return "stream_json";
    case runtime::SessionTransport::LegacyPipe:
        return "legacy";
    case runtime::SessionTransport::InteractiveTerminal:
    case runtime::SessionTransport::ExecSingleTurn:
    default:
        return "pty";
    }
}

struct BeaconSnapshotData {
    json active_instances = json::array();
    std::string self_instance_id;
};

BeaconSnapshotData activeInstancesFromBeacon(unsigned int self_pid) {
    BeaconSnapshotData result;
    std::ifstream input(beaconPathPortable(), std::ios::binary);
    if (!input) {
        return result;
    }
    try {
        const json payload = json::parse(
            std::string((std::istreambuf_iterator<char>(input)),
                        std::istreambuf_iterator<char>()));
        if (!payload.is_array()) {
            return result;
        }
        for (const auto& entry : payload) {
            if (!entry.is_object()) {
                continue;
            }
            const unsigned int pid = entry.value("pid", 0u);
            if (pid == 0 || !isProcessRunningPortable(pid)) {
                continue;
            }
            const std::string instance_id = trimCopy(
                entry.value("instance_id", entry.value("session_id", std::string{})));
            if (pid == self_pid && result.self_instance_id.empty()) {
                result.self_instance_id = instance_id;
            }
            result.active_instances.push_back(json{
                {"instance_id", instance_id},
                {"session_id", entry.value("session_id", std::string{})},
                {"pid", pid},
                {"hwnd", entry.value("hwnd", 0ULL)},
                {"started_at", entry.value("started_at", 0ULL)},
                {"cmd_path", entry.value("cmd_path", std::string{})},
                {"resp_path", entry.value("resp_path", std::string{})},
                {"events_path", entry.value("events_path", std::string{})},
                {"run_artifact_dir", entry.value("run_artifact_dir", std::string{})},
                {"artifact_dir", entry.value("artifact_dir", std::string{})},
                {"is_self", pid == self_pid},
            });
        }
    } catch (...) {
    }
    return result;
}

} // namespace

std::string SessionRestoreService::buildSnapshot(const SnapshotContext& context) const {
    json snap;
    snap["status"] = "ok";
    snap["hwnd"] = static_cast<unsigned long long>(context.hwnd_value);
    snap["tab"] = context.current_tab;
    snap["phase"] = context.phase_label;
    snap["team_mode"] = teamRunModeWireValue(context.wf.run_mode);
    snap["agents"] = countTreeAgents(context.wf.tree_agents);
    snap["chat_lines"] = context.wf.chat_lines.size();
    snap["prompt"] = context.prompt_text;
    snap["task"] = context.wf.current_task_utf8;
    snap["project_scan_status"] = context.wf.project_scan_status;
    snap["project_scan_error"] = context.wf.project_scan_error;
    snap["project_summary"] = context.wf.project_summary;
    snap["local_environment_note"] = context.wf.local_environment_note;
    snap["session_id"] = context.wf.session_id;
    snap["session_title"] = context.wf.session_title;
    snap["window_title"] = context.window_title;
    snap["team_plan_path"] = utf8PathString(context.team_plan_path);
    snap["selected_agent"] = context.selected_agent_id;
    snap["selected_terminal_id"] = context.selected_terminal_id;
    snap["terminal_tab_count"] = context.terminal_tab_count;
    snap["terminal_mode"] = "readable";
    snap["terminal_show_low_signal"] = context.terminal_show_low_signal;
    snap["mcp_status"] = context.wf.mcp_status;
    snap["mcp_detail"] = context.wf.mcp_detail;
    snap["trust_status"] = context.wf.trust_status;
    snap["pending_trust_project"] = context.wf.pending_trust_project;
    snap["headless_prompts"] = false;
    snap["background_launch_mode"] = context.background_launch_mode;
    snap["network_available"] = context.wf.network_available;
    snap["pending_resumes"] = context.wf.pending_agent_resumes.size();
    snap["simple_execution_agent"] = context.wf.simple_execution_agent;
    snap["simple_supervisor_agent"] = context.wf.simple_supervisor_agent;

    json pending_resume_agents = json::array();
    for (const auto& [agent_id, pending] : context.wf.pending_agent_resumes) {
        pending_resume_agents.push_back({
            {"agent_id", agent_id},
            {"wait_for_network", pending.wait_for_network},
            {"automatic_retry", pending.automatic_retry},
            {"resume_attempts", pending.resume_attempts},
            {"next_retry_tick", pending.next_retry_tick},
            {"detail", tailExcerpt(pending.detail, 240)},
        });
    }
    snap["pending_resume_agents"] = pending_resume_agents;
    snap["automation_prefix"] = context.automation_prefix;
    snap["artifact_dir"] = utf8PathString(context.artifact_dir);
    snap["cmd_path"] = utf8PathString(context.automation_cmd_path);
    snap["resp_path"] = utf8PathString(context.automation_resp_path);
    {
        std::error_code bec;
        snap["beacon_path"] =
            utf8PathString(std::filesystem::temp_directory_path(bec) /
                           "wizard_team_app" / "active_instances.json");
    }
    snap["run_artifact_dir"] = utf8PathString(context.run_artifact_dir);
    snap["run_log_path"] = utf8PathString(context.run_log_path);
    snap["restore_state_path"] = utf8PathString(context.restore_state_path);
    snap["session_id"] = context.wf.session_id;
    snap["session_id_display"] = compactSessionIdDisplay(context.wf.session_id);
    snap["shutdown_reason"] = context.wf.shutdown_reason;
    snap["shutdown_state"] = "running";
    snap["default_provider"] = launchPresetNameLocal(context.default_profile.preset);
    if (context.launch_profile_to_json) {
        snap["default_profile"] = context.launch_profile_to_json(context.default_profile);
    }
    snap["fenrus_launcher_selection"] =
        context.fenrus_launcher_override ? launchPresetNameLocal(*context.fenrus_launcher_override)
                                         : "default";
    snap["fenrus_launcher_follows_shared_profile"] =
        context.fenrus_launcher_follows_shared_profile;
    snap["codex_cli_available"] = context.codex_cli_available;
    snap["codex_cli_path"] = context.codex_cli_path;
    snap["open_incident_count"] = context.open_incident_count;
    snap["sidebar_art_enabled"] = context.sidebar_art_enabled;
    snap["sidebar_art_frame"] = context.sidebar_art_frame;

    json providers = json::object();
    json backends = json::object();
    json statuses = json::object();
    json status_reasons = json::object();
    json needs_attention = json::object();
    json attention_summaries = json::object();
    json approval_states = json::object();
    json children = json::object();
    json protocol_states = json::object();
    json waiting_for_server = json::object();
    json server_wait_ms = json::object();
    json desired_profiles = json::object();
    json session_profiles = json::object();

    std::function<void(const std::vector<TreeAgent>&)> append = [&](const std::vector<TreeAgent>& agents) {
        for (const auto& agent : agents) {
            const LaunchProfile desired_profile = context.profile_for_agent(agent.id);
            desired_profiles[agent.id] = context.launch_profile_to_json(desired_profile);
            statuses[agent.id] = context.status_for_agent
                ? context.status_for_agent(agent.id, agent.status)
                : agent.status;
            status_reasons[agent.id] = context.status_reason_for_agent(agent.id);
            const bool attention_needed = context.recovery_attention_for_agent
                ? context.recovery_attention_for_agent(agent.id)
                : false;
            needs_attention[agent.id] = attention_needed;
            attention_summaries[agent.id] = context.attention_summary_for_agent
                ? context.attention_summary_for_agent(agent.id)
                : std::string{};
            approval_states[agent.id] = context.approval_state_for_agent(agent.id);
            children[agent.id] = json::array();
            for (const auto& child : agent.children) {
                children[agent.id].push_back(child.id);
            }

            runtime::Session* session = context.host.findLatestSessionByPrefix(agent.id);
            if (session) {
                const json session_state = session->snapshotState();
                providers[agent.id] = session->providerName();
                backends[agent.id] = transportLabel(session->transport());
                session_profiles[agent.id] = session_state.value("launch_profile", json(nullptr));
                if (session->serverTurnStarted() && session->awaitingResponse()) {
                    protocol_states[agent.id] = "response_in_progress";
                } else if (session->awaitingResponse()) {
                    protocol_states[agent.id] = "launching_request";
                } else if (context.wf.pending_agent_resumes.contains(agent.id)) {
                    protocol_states[agent.id] = "paused";
                } else {
                    protocol_states[agent.id] = "idle";
                }
                waiting_for_server[agent.id] = session->serverTurnStarted() && session->awaitingResponse();
                server_wait_ms[agent.id] = session->serverWaitDurationMs();
            } else {
                providers[agent.id] = context.provider_for_agent(agent.id, desired_profile);
                backends[agent.id] = (desired_profile.interactive_backend == SessionBackend::StreamJson)
                    ? "stream_json"
                    : ((desired_profile.preset == LaunchPreset::ClaudeCode ||
                        desired_profile.preset == LaunchPreset::Codex) &&
                       desired_profile.interactive_backend == SessionBackend::ConPty)
                          ? "pty"
                          : "legacy";
                session_profiles[agent.id] = nullptr;
                protocol_states[agent.id] =
                    context.wf.pending_agent_resumes.contains(agent.id) ? "paused" : "idle";
                waiting_for_server[agent.id] = false;
                server_wait_ms[agent.id] = 0;
            }
            append(agent.children);
        }
    };
    append(context.wf.tree_agents);

    snap["active_provider_by_agent"] = providers;
    snap["session_backend_by_agent"] = backends;
    snap["agent_status_by_agent"] = statuses;
    snap["agent_status_reason_by_agent"] = status_reasons;
    snap["agent_needs_attention_by_agent"] = needs_attention;
    snap["agent_attention_summary_by_agent"] = attention_summaries;
    snap["agent_approval_state_by_agent"] = approval_states;
    snap["tree_children_by_agent"] = children;
    snap["agent_protocol_state_by_agent"] = protocol_states;
    snap["agent_waiting_for_server_by_agent"] = waiting_for_server;
    snap["agent_server_wait_ms_by_agent"] = server_wait_ms;
    snap["desired_launch_profile_by_agent"] = desired_profiles;
    snap["session_launch_profile_by_agent"] = session_profiles;

    json recent = json::array();
    for (const auto& entry : context.wf.recent_restore_entries) {
        recent.push_back({
            {"state_path", utf8PathString(entry.state_path)},
            {"run_dir", utf8PathString(entry.run_dir)},
            {"session_id", entry.session_id},
            {"session_id_display", compactSessionIdDisplay(entry.session_id)},
            {"session_title", entry.session_title},
            {"task_excerpt", entry.task_excerpt},
            {"phase", entry.phase},
            {"saved_at", entry.saved_at},
            {"project_path", entry.project_path},
            {"session_pid", entry.session_pid},
            {"shutdown_state", entry.shutdown_state},
        });
    }
    snap["recent_restore_sessions"] = recent;
    snap["token_metrics"] = json{
        {"total_agent_calls", context.wf.token_metrics.total_agent_calls},
        {"preprocessed_calls", context.wf.token_metrics.preprocessed_calls},
        {"local_llm_calls", context.wf.token_metrics.local_llm_calls},
        {"fallback_count", context.wf.token_metrics.fallback_count},
        {"estimated_tokens_saved", context.wf.token_metrics.estimated_tokens_saved},
        {"interactive_sessions", context.wf.token_metrics.interactive_sessions},
        {"subworker_light_model_launches", context.wf.token_metrics.subworker_light_model_launches},
        {"subworker_strong_model_launches", context.wf.token_metrics.subworker_strong_model_launches},
        {"subworker_escalations", context.wf.token_metrics.subworker_escalations},
    };
    json worker_subplans = json::object();
    for (const auto& [agent_id, subplan] : context.wf.worker_subplan_states) {
        worker_subplans[agent_id] = workerSubplanStateToJson(subplan);
    }
    snap["worker_subplan_states"] = worker_subplans;
    json completion_reviews = json::object();
    for (const auto& [agent_id, review] : context.wf.completion_review_states) {
        completion_reviews[agent_id] = completionReviewStateToJson(review);
    }
    snap["completion_review_states"] = completion_reviews;

    if (context.wf.active_plan_draft.has_value()) {
        snap["active_plan_draft"] = planDraftToJson(*context.wf.active_plan_draft);
    }
    json workstreams = json::object();
    json workflow_graph = json::array();
    for (const auto& [workstream_id, workstream] : context.wf.workstreams) {
        workstreams[workstream_id] = workstreamToJson(workstream);
        workflow_graph.push_back(json{
            {"id", workstream_id},
            {"agent_id", workstream.agent_id},
            {"status", workstream.meta.status},
            {"dependencies", workstream.meta.dependencies},
            {"blockers", workstream.meta.blockers},
            {"accepted", workstream.accepted},
            {"ready_to_schedule", workstream.ready_to_schedule},
        });
    }
    snap["workstreams"] = workstreams;
    snap["workflow_graph"] = workflow_graph;

    json task_nodes = json::object();
    for (const auto& [task_id, task] : context.wf.task_nodes) {
        task_nodes[task_id] = taskNodeToJson(task);
    }
    snap["task_nodes"] = task_nodes;

    json review_gates = json::object();
    json reviewer_decisions = json::object();
    for (const auto& [gate_id, gate] : context.wf.review_gates) {
        review_gates[gate_id] = reviewGateToJson(gate);
        reviewer_decisions[gate.scope_id] = json{
            {"stage", gate.stage},
            {"blocking_reviewer", gate.blocking_reviewer},
            {"decision", gate.decision},
            {"reason", gate.decision_reason},
            {"active", gate.active},
        };
    }
    snap["review_gates"] = review_gates;
    snap["reviewer_decisions"] = reviewer_decisions;

    json interventions = json::object();
    for (const auto& [item_id, intervention] : context.wf.interventions) {
        interventions[item_id] = interventionToJson(intervention);
    }
    snap["interventions"] = interventions;

    json follow_up_items = json::object();
    for (const auto& [item_id, item] : context.wf.follow_up_items) {
        follow_up_items[item_id] = followUpItemToJson(item);
    }
    snap["follow_up_items"] = follow_up_items;
    snap["inspection_state"] = runInspectionStateToJson(context.wf.inspection_state);

    const bool has_v1_runtime_metadata =
        context.wf.startup_tick != 0 ||
        context.wf.last_activity_tick != 0 ||
        !trimCopy(context.wf.last_activity_event).empty() ||
        !trimCopy(context.wf.recent_result_summary).empty();
    if (has_v1_runtime_metadata) {
        const unsigned int pid = currentProcessIdPortable();
        const BeaconSnapshotData beacon_snapshot = activeInstancesFromBeacon(pid);
        const std::string instance_id =
            !beacon_snapshot.self_instance_id.empty()
                ? beacon_snapshot.self_instance_id
                : context.wf.session_id;
        snap["contract_version"] = "1.0.0";
        snap["instance_id"] = instance_id;
        snap["pid"] = pid;
        snap["process_identity"] = json{
            {"instance_id", instance_id},
            {"pid", pid},
            {"hwnd", static_cast<unsigned long long>(context.hwnd_value)},
            {"session_id", context.wf.session_id},
        };
        if (context.wf.startup_tick != 0) {
            snap["startup_tick"] = context.wf.startup_tick;
        }
        if (context.wf.last_activity_tick != 0) {
            snap["last_activity_tick"] = context.wf.last_activity_tick;
        }
        if (!trimCopy(context.wf.last_activity_event).empty()) {
            snap["last_activity_event"] = context.wf.last_activity_event;
        }
        if (!trimCopy(context.wf.last_activity_detail).empty()) {
            snap["last_activity_detail"] = context.wf.last_activity_detail;
        }
        if (!trimCopy(context.wf.recent_result_summary).empty()) {
            snap["recent_result_summary"] = context.wf.recent_result_summary;
        }
        snap["task_state"] = json{
            {"phase", context.phase_label},
            {"team_mode", teamRunModeWireValue(context.wf.run_mode)},
            {"current_task", context.wf.current_task_utf8},
            {"workers_launched", context.wf.workers_launched},
            {"active_worker_count", context.wf.active_worker_count},
            {"workers_done", context.wf.workers_done},
            {"workers_errored", context.wf.workers_errored},
            {"pending_resumes", context.wf.pending_agent_resumes.size()},
        };
        snap["watchdog_state"] = json{
            {"open_incident_count", context.open_incident_count},
            {"state_audit_running", context.wf.state_audit_running},
            {"network_available", context.wf.network_available},
            {"network_probe_failures", context.wf.network_probe_failures},
            {"pending_resumes", context.wf.pending_agent_resumes.size()},
        };
        if (!beacon_snapshot.active_instances.empty()) {
            snap["active_instances"] = beacon_snapshot.active_instances;
            snap["active_instance_count"] =
                snap["active_instances"].is_array() ? snap["active_instances"].size() : 0;
        }
    }
    return sanitizeJsonForDump(snap).dump();
}

std::optional<SessionRestoreService::RestoreData> SessionRestoreService::loadRestoreState(
    const LoadRestoreContext& context) const {
    std::string stage = "initial";
    try {
    if (context.state_path.empty()) {
        return std::nullopt;
    }

    if (!repairMissingRestoreMainFile(context.state_path, nullptr)) {
        std::error_code missing_ec;
        if (!std::filesystem::exists(context.state_path, missing_ec)) {
            return std::nullopt;
        }
    }

    stage = "open";
    std::ifstream input(context.state_path, std::ios::binary);
    if (!input) {
        return std::nullopt;
    }

    json payload;
    try {
        stage = "parse";
        payload = json::parse(
            std::string((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>()));
    } catch (...) {
        return std::nullopt;
    }

    stage = "sidecars";
    if (payload.contains("payload_sidecars") && payload["payload_sidecars"].is_object()) {
        const auto load_sidecar = [&](std::string_view key) {
            const auto sidecar =
                loadNamedRestoreSidecar(context.state_path, &payload["payload_sidecars"], key);
            if (!sidecar.has_value()) {
                return;
            }
            if ((key == "summary_payload" ||
                 key == "ui_state_payload" ||
                 key == "pending_resumes_payload") &&
                sidecar->is_object()) {
                for (auto sidecar_it = sidecar->begin(); sidecar_it != sidecar->end(); ++sidecar_it) {
                    payload[sidecar_it.key()] = sidecar_it.value();
                }
            } else if (key == "runtime_liveness_payload") {
                mergeRuntimeLivenessPayload(payload, *sidecar);
            } else {
                payload[std::string(key)] = *sidecar;
            }
        };
        load_sidecar("summary_payload");
        load_sidecar("runtime_payload");
        load_sidecar("runtime_liveness_payload");
        load_sidecar("ui_state_payload");
        load_sidecar("pending_resumes_payload");
        load_sidecar("chat_lines");
        load_sidecar("tree_agents");
        load_sidecar("processes");
    }

    stage = "restore_header";
    RestoreData data;
    data.wf.erana_enabled = context.erana_enabled;
    data.restored_shutdown_state = classifyPersistedShutdownState(
        payload.value("shutdown_state", std::string{}),
        payload.value("shutdown_snapshot", false),
        payload.value("session_pid", static_cast<unsigned int>(0)));

    TeamWorkflowState& wf = data.wf;
    wf.session_id = context.fallback_session_id;
    wf.startup_tick = context.current_tick_ms;
    wf.last_activity_tick = context.current_tick_ms;
    wf.last_activity_event = "restored";
    wf.last_activity_detail.clear();
    wf.recent_result_summary.clear();

    const bool preserve_fallback_session_id = !trimCopy(context.fallback_session_id).empty();
    std::string restored_session_id = payload.value("session_id", std::string{});
    if (!preserve_fallback_session_id && !trimCopy(restored_session_id).empty()) {
        wf.session_id = restored_session_id;
    }
    wf.current_task_utf8 = payload.value("current_task", std::string{});
    wf.target_project_path = inferTaskProjectPath(
        wf.current_task_utf8,
        payload.value("target_project_path", std::string{}));
    const std::string restore_project_key = projectPathKey(wf.target_project_path);
    wf.local_environment_note = payload.value("local_environment_note", std::string{});
    if (!wf.target_project_path.empty()) {
        const std::string detected_note =
            detectLocalEnvironmentNote(std::filesystem::path(wf.target_project_path));
        if (!detected_note.empty() &&
            wf.local_environment_note.find(detected_note) == std::string::npos) {
            if (!wf.local_environment_note.empty()) {
                wf.local_environment_note += "\n";
            }
            wf.local_environment_note += detected_note;
        }
    }
    if (payload.contains("session_title") && payload["session_title"].is_string()) {
        wf.session_title = payload["session_title"].get<std::string>();
    } else if (context.derive_session_title) {
        wf.session_title = context.derive_session_title(wf.current_task_utf8, wf.target_project_path);
    }
    {
        stage = "run_mode";
        const std::string run_mode = toLowerCopy(payload.value("team_mode", std::string{"full"}));
        if (run_mode == "agent") {
            wf.run_mode = TeamRunMode::Agent;
        } else if (run_mode == "simple") {
            wf.run_mode = TeamRunMode::Simple;
        } else {
            wf.run_mode = TeamRunMode::Full;
        }
    }
    stage = "basic_fields";
    wf.erasmus_plan = payload.value("erasmus_plan", std::string{});
    wf.erasmus_history = payload.value("erasmus_history", std::string{});
    wf.fenrus_history = payload.value("fenrus_history", std::string{});
    wf.simple_execution_agent = payload.value("simple_execution_agent", std::string{});
    wf.simple_supervisor_agent = payload.value("simple_supervisor_agent", std::string{});
    wf.project_summary = payload.value("project_summary", std::string{});
    wf.project_scan_status = payload.value(
        "project_scan_status",
        wf.project_summary.empty() ? std::string("idle") : std::string("ok"));
    wf.project_scan_error = payload.value("project_scan_error", std::string{});
    wf.synthesis_result = payload.value("synthesis_result", std::string{});
    wf.validation_result = payload.value("validation_result", std::string{});
    wf.synthesis_agent_id = payload.value("synthesis_agent_id", std::string{"erasmus"});
    wf.validation_agent_id = payload.value("validation_agent_id", std::string{"fenrus"});
    wf.workers_launched = payload.value("workers_launched", false);
    wf.active_worker_count = payload.value("active_worker_count", kWorkerCount);
    wf.review_round = payload.value("review_round", 0);
    wf.plan_recovery_attempts = payload.value("plan_recovery_attempts", 0);
    wf.oversight_round = payload.value("oversight_round", 0);
    wf.workers_done = payload.value("workers_done", 0);
    wf.workers_errored = payload.value("workers_errored", 0);
    wf.plan_review_pending = payload.value("plan_review_pending", false);
    wf.plan_revision_prompt_pending = payload.value("plan_revision_prompt_pending", false);
    wf.mcp_status = payload.value("mcp_status", std::string{"not_checked"});
    wf.mcp_detail = payload.value("mcp_detail", std::string{});
    wf.trust_status = payload.value("trust_status", std::string{"not_checked"});
    wf.pending_trust_project = payload.value("pending_trust_project", std::string{});
    wf.codex_mcp_ready = payload.value("codex_mcp_ready", false);
    wf.network_available = payload.value("network_available", true);
    wf.network_probe_failures = payload.value("network_probe_failures", wf.network_available ? 0 : 2);
    wf.phase = phaseFromLabel(payload.value("phase", std::string{"idle"}));
    wf.startup_tick = payload.value("startup_tick", wf.startup_tick);
    wf.last_activity_tick = payload.value("last_activity_tick", wf.last_activity_tick);
    wf.last_activity_event = payload.value("last_activity_event", wf.last_activity_event);
    wf.last_activity_detail = payload.value("last_activity_detail", std::string{});
    wf.recent_result_summary = payload.value("recent_result_summary", std::string{});

    stage = "erana_advice";
    wf.erana_advice_by_scope.clear();
    if (payload.contains("erana_advice_by_scope") && payload["erana_advice_by_scope"].is_object()) {
        for (auto it = payload["erana_advice_by_scope"].begin();
             it != payload["erana_advice_by_scope"].end();
             ++it) {
            if (it.value().is_string()) {
                wf.erana_advice_by_scope[it.key()] = it.value().get<std::string>();
            }
        }
    }

    stage = "deferred_follow_up_notes";
    wf.deferred_follow_up_notes.clear();
    if (payload.contains("deferred_follow_up_notes") &&
        payload["deferred_follow_up_notes"].is_array()) {
        for (const auto& item : payload["deferred_follow_up_notes"]) {
            if (item.is_string()) {
                wf.deferred_follow_up_notes.push_back(item.get<std::string>());
            }
        }
    }

    stage = "follow_up_items";
    wf.follow_up_items.clear();
    if (payload.contains("follow_up_items") && payload["follow_up_items"].is_object()) {
        for (auto it = payload["follow_up_items"].begin();
             it != payload["follow_up_items"].end();
             ++it) {
            wf.follow_up_items[it.key()] = followUpItemFromJson(it.value());
        }
    }

    stage = "interventions";
    wf.interventions.clear();
    if (payload.contains("interventions") && payload["interventions"].is_object()) {
        for (auto it = payload["interventions"].begin();
             it != payload["interventions"].end();
             ++it) {
            wf.interventions[it.key()] = interventionFromJson(it.value());
        }
    }

    stage = "active_plan_draft";
    wf.active_plan_draft.reset();
    if (payload.contains("active_plan_draft") && payload["active_plan_draft"].is_object()) {
        wf.active_plan_draft = planDraftFromJson(payload["active_plan_draft"]);
    }

    stage = "workstreams";
    wf.workstreams.clear();
    if (payload.contains("workstreams") && payload["workstreams"].is_object()) {
        for (auto it = payload["workstreams"].begin();
             it != payload["workstreams"].end();
             ++it) {
            wf.workstreams[it.key()] = workstreamFromJson(it.value());
        }
    }

    stage = "task_nodes";
    wf.task_nodes.clear();
    if (payload.contains("task_nodes") && payload["task_nodes"].is_object()) {
        for (auto it = payload["task_nodes"].begin();
             it != payload["task_nodes"].end();
             ++it) {
            wf.task_nodes[it.key()] = taskNodeFromJson(it.value());
        }
    }

    stage = "review_gates";
    wf.review_gates.clear();
    if (payload.contains("review_gates") && payload["review_gates"].is_object()) {
        for (auto it = payload["review_gates"].begin();
             it != payload["review_gates"].end();
             ++it) {
            wf.review_gates[it.key()] = reviewGateFromJson(it.value());
        }
    }

    stage = "inspection_state";
    if (payload.contains("inspection_state") && payload["inspection_state"].is_object()) {
        wf.inspection_state = runInspectionStateFromJson(payload["inspection_state"]);
    } else {
        wf.inspection_state = RunInspectionState{};
    }
    wf.next_workflow_object_id = payload.value("next_workflow_object_id", 0);

    stage = "selection";
    data.current_tab = payload.value("current_tab", 0);
    data.selected_agent_id = payload.value("selected_agent_id", std::string{});
    data.selected_terminal_agent_id =
        payload.value("selected_terminal_agent_id", std::string{});
    data.terminal_show_low_signal = payload.value("terminal_show_low_signal", false);

    data.default_profile =
        payload.contains("default_profile") && payload["default_profile"].is_object()
        ? launchProfileFromJson(payload["default_profile"], context.launch_profile_from_json)
        : LaunchProfile{};

    stage = "agent_overrides";
    data.agent_overrides.clear();
    if (payload.contains("agent_overrides") && payload["agent_overrides"].is_object()) {
        for (auto it = payload["agent_overrides"].begin();
             it != payload["agent_overrides"].end();
             ++it) {
            if (it.value().is_object()) {
                data.agent_overrides[it.key()] =
                    launchProfileFromJson(it.value(), context.launch_profile_from_json);
            }
        }
    }

    stage = "fenrus_selection";
    std::string fenrus_selection = toLowerCopy(trimCopy(
        payload.value("fenrus_launcher_selection", std::string{})));
    if (!fenrus_selection.empty() && fenrus_selection != "default") {
        data.fenrus_launcher_override = launchPresetFromName(fenrus_selection);
        data.fenrus_launcher_follows_shared_profile =
            payload.value("fenrus_launcher_follows_shared_profile", false);
    } else if (auto it = data.agent_overrides.find("fenrus");
               it != data.agent_overrides.end() && !it->second.use_default) {
        data.fenrus_launcher_override = it->second.preset;
    }

    stage = "tree_agents";
    wf.tree_agents.clear();
    if (payload.contains("tree_agents") && payload["tree_agents"].is_array()) {
        for (const auto& item : payload["tree_agents"]) {
            wf.tree_agents.push_back(treeAgentFromJson(item));
        }
    }
    if (wf.erana_enabled && !findTreeAgent(wf.tree_agents, kEranaId)) {
        wf.tree_agents.push_back({kEranaId, L"Erana", "overseer", "waiting", {}});
    }

    stage = "chat_lines";
    wf.chat_lines.clear();
    if (payload.contains("chat_lines") && payload["chat_lines"].is_array()) {
        for (const auto& line : payload["chat_lines"]) {
            wf.chat_lines.push_back(chatLineFromJson(line));
        }
    }
    data.current_session_chat_start_index = std::min(
        payload.value("current_session_chat_start_index", static_cast<size_t>(0)),
        wf.chat_lines.size());

    stage = "worker_finished";
    wf.worker_finished.clear();
    if (payload.contains("worker_finished") && payload["worker_finished"].is_object()) {
        for (auto it = payload["worker_finished"].begin();
             it != payload["worker_finished"].end();
             ++it) {
            wf.worker_finished[it.key()] = it.value().get<bool>();
        }
    }

    stage = "last_completed_response";
    wf.last_completed_response.clear();
    if (payload.contains("last_completed_response") &&
        payload["last_completed_response"].is_object()) {
        for (auto it = payload["last_completed_response"].begin();
             it != payload["last_completed_response"].end();
             ++it) {
            wf.last_completed_response[it.key()] = it.value().get<std::string>();
        }
    }

    stage = "worker_subplans";
    wf.worker_subplan_states.clear();
    if (payload.contains("worker_subplan_states") &&
        payload["worker_subplan_states"].is_object()) {
        for (auto it = payload["worker_subplan_states"].begin();
             it != payload["worker_subplan_states"].end();
             ++it) {
            wf.worker_subplan_states[it.key()] = workerSubplanStateFromJson(it.value());
        }
    }

    stage = "completion_reviews";
    wf.completion_review_states.clear();
    if (payload.contains("completion_review_states") &&
        payload["completion_review_states"].is_object()) {
        for (auto it = payload["completion_review_states"].begin();
             it != payload["completion_review_states"].end();
             ++it) {
            wf.completion_review_states[it.key()] = completionReviewStateFromJson(it.value());
        }
    }

    stage = "worker_redirects";
    wf.worker_redirects_without_progress.clear();
    if (payload.contains("worker_redirects_without_progress") &&
        payload["worker_redirects_without_progress"].is_object()) {
        for (auto it = payload["worker_redirects_without_progress"].begin();
             it != payload["worker_redirects_without_progress"].end();
             ++it) {
            wf.worker_redirects_without_progress[it.key()] = it.value().get<int>();
        }
    }

    stage = "worker_progress_markers";
    wf.worker_progress_marker_at_redirect.clear();
    if (payload.contains("worker_progress_marker_at_redirect") &&
        payload["worker_progress_marker_at_redirect"].is_object()) {
        for (auto it = payload["worker_progress_marker_at_redirect"].begin();
             it != payload["worker_progress_marker_at_redirect"].end();
             ++it) {
            wf.worker_progress_marker_at_redirect[it.key()] = it.value().get<std::string>();
        }
    }

    stage = "worker_transcript_sizes";
    wf.worker_transcript_size_at_redirect.clear();
    if (payload.contains("worker_transcript_size_at_redirect") &&
        payload["worker_transcript_size_at_redirect"].is_object()) {
        for (auto it = payload["worker_transcript_size_at_redirect"].begin();
             it != payload["worker_transcript_size_at_redirect"].end();
             ++it) {
            wf.worker_transcript_size_at_redirect[it.key()] = it.value().get<size_t>();
        }
    }

    stage = "worker_redirect_instruction";
    wf.worker_last_redirect_instruction.clear();
    if (payload.contains("worker_last_redirect_instruction") &&
        payload["worker_last_redirect_instruction"].is_object()) {
        for (auto it = payload["worker_last_redirect_instruction"].begin();
             it != payload["worker_last_redirect_instruction"].end();
             ++it) {
            wf.worker_last_redirect_instruction[it.key()] = it.value().get<std::string>();
        }
    }

    stage = "leader_transcript_sizes";
    wf.leader_transcript_size_at_note.clear();
    if (payload.contains("leader_transcript_size_at_note") &&
        payload["leader_transcript_size_at_note"].is_object()) {
        for (auto it = payload["leader_transcript_size_at_note"].begin();
             it != payload["leader_transcript_size_at_note"].end();
             ++it) {
            wf.leader_transcript_size_at_note[it.key()] = it.value().get<size_t>();
        }
    }

    stage = "leader_last_peer_note";
    wf.leader_last_peer_note.clear();
    if (payload.contains("leader_last_peer_note") &&
        payload["leader_last_peer_note"].is_object()) {
        for (auto it = payload["leader_last_peer_note"].begin();
             it != payload["leader_last_peer_note"].end();
             ++it) {
            wf.leader_last_peer_note[it.key()] = it.value().get<std::string>();
        }
    }

    stage = "token_metrics";
    wf.token_metrics = {};
    if (payload.contains("token_metrics") && payload["token_metrics"].is_object()) {
        const auto& metrics = payload["token_metrics"];
        wf.token_metrics.total_agent_calls = metrics.value("total_agent_calls", 0);
        wf.token_metrics.preprocessed_calls = metrics.value("preprocessed_calls", 0);
        wf.token_metrics.local_llm_calls = metrics.value("local_llm_calls", 0);
        wf.token_metrics.fallback_count = metrics.value("fallback_count", 0);
        wf.token_metrics.estimated_tokens_saved = metrics.value("estimated_tokens_saved", 0);
        wf.token_metrics.interactive_sessions = metrics.value("interactive_sessions", 0);
        wf.token_metrics.subworker_light_model_launches =
            metrics.value("subworker_light_model_launches", 0);
        wf.token_metrics.subworker_strong_model_launches =
            metrics.value("subworker_strong_model_launches", 0);
        wf.token_metrics.subworker_escalations = metrics.value("subworker_escalations", 0);
    }

    stage = "pending_resumes";
    wf.pending_agent_resumes.clear();
    wf.legacy_prompt_tags.clear();
    wf.legacy_prompt_agents.clear();
    wf.legacy_prompt_bodies.clear();
    if (payload.contains("pending_agent_resumes") &&
        payload["pending_agent_resumes"].is_object()) {
        for (auto it = payload["pending_agent_resumes"].begin();
             it != payload["pending_agent_resumes"].end();
             ++it) {
            if (!pendingResumeBelongsToRestoreProject(it.value(), restore_project_key)) {
                continue;
            }
            PendingResume resume;
            resume.prompt = it.value().value("prompt", std::string{});
            resume.tag = it.value().value("tag", std::string{});
            resume.detail = it.value().value("detail", std::string{});
            resume.wait_for_network = it.value().value("wait_for_network", false);
            // A user-initiated restart is an implicit "try again" signal: drop
            // prior retry-exhaustion bookkeeping so periodic resume can poke
            // the agent, unless the failure is a permanent provider-capacity
            // block (those stay paused pending manual redirection).
            const bool capacity_block = looksLikeProviderCapacityFailure(resume.detail);
            resume.automatic_retry = !capacity_block;
            resume.resume_attempts = 0;
            resume.queued_tick = it.value().value("queued_tick", context.current_tick_ms);
            resume.next_retry_tick = 0;
            wf.pending_agent_resumes[it.key()] = std::move(resume);
        }
    }

    stage = "legacy_prompt_processes";
    if (payload.contains("legacy_prompt_processes") &&
        payload["legacy_prompt_processes"].is_object()) {
        for (auto it = payload["legacy_prompt_processes"].begin();
             it != payload["legacy_prompt_processes"].end();
             ++it) {
            wf.legacy_prompt_tags[it.key()] = it.value().value("tag", std::string{});
            wf.legacy_prompt_agents[it.key()] =
                it.value().value("agent_id", std::string{});
            wf.legacy_prompt_bodies[it.key()] = it.value().value("prompt", std::string{});
        }
    }

    stage = "processes";
    data.session_states.clear();
    if (payload.contains("processes") && payload["processes"].is_array()) {
        data.session_states.reserve(payload["processes"].size());
        for (const auto& item : payload["processes"]) {
            if (!runtimeSessionBelongsToRestoreProject(item, restore_project_key)) {
                continue;
            }
            data.session_states.push_back(item);
        }
    }

    data.chat_input_text = payload.value("chat_input",
        payload.value("prompt_edit", std::string{}));
    data.terminal_input_text = payload.value("terminal_input", std::string{});
    repairRestoredPlannedWorkersInTree(wf);
    normalizeRestoredPlanningGateState(wf);
    return data;
    } catch (const std::exception& ex) {
        throw std::runtime_error("loadRestoreState(" + stage + "): " + ex.what());
    }
}

SessionRestoreService::ReplayRestoreResult SessionRestoreService::replayRestoreSessions(
    const ReplayRestoreContext& context) const {
    ReplayRestoreResult result;
    TeamWorkflowState& wf = context.data.wf;

    for (const auto& item : context.data.session_states) {
        if (!isRestorableRuntimeSessionState(item)) {
            continue;
        }
        const std::string serialized_process_id = item.value("id", std::string{});
        const std::string serialized_base_id =
            context.resolve_agent_id_for_session
                ? context.resolve_agent_id_for_session(serialized_process_id)
                : serialized_process_id;
        if (!serialized_base_id.empty() && wf.pending_agent_resumes.contains(serialized_base_id)) {
            continue;
        }

        std::string process_id = serialized_process_id;
        if (context.restore_runtime_session) {
            if (const std::string restored_process_id = context.restore_runtime_session(item);
                !restored_process_id.empty()) {
                process_id = restored_process_id;
            }
        }
        if (process_id.empty()) {
            continue;
        }
        const std::string base_id =
            context.resolve_agent_id_for_session
                ? context.resolve_agent_id_for_session(process_id)
                : process_id;
        if (base_id.empty() || wf.pending_agent_resumes.contains(base_id)) {
            continue;
        }

        if (item.contains("current_run_task") && item["current_run_task"].is_object()) {
            PendingResume resume;
            resume.prompt = item["current_run_task"].value("prompt", std::string{});
            resume.tag = item["current_run_task"].value("tag", std::string{});
            resume.detail =
                "This Codex turn was interrupted when Team App closed. Continue to rerun this step.";
            resume.automatic_retry = true;
            resume.queued_tick = context.current_tick_ms;
            wf.pending_agent_resumes[base_id] = std::move(resume);
        } else if (item.contains("failed_run") && item["failed_run"].is_object()) {
            PendingResume resume;
            resume.prompt = item["failed_run"].value("prompt", std::string{});
            resume.tag = item["failed_run"].value("tag", std::string{});
            resume.detail = item["failed_run"].value("detail", std::string{});
            resume.automatic_retry = !looksLikeProviderCapacityFailure(resume.detail) &&
                (item["failed_run"].value("likely_transient", false) ||
                 (context.is_recoverable_failed_turn &&
                  context.is_recoverable_failed_turn(resume.detail)));
            resume.queued_tick = context.current_tick_ms;
            wf.pending_agent_resumes[base_id] = std::move(resume);
        }
    }

    for (const auto& [agent_id, _] : wf.pending_agent_resumes) {
        if (TreeAgent* agent = findTreeAgentMutable(wf.tree_agents, agent_id)) {
            if (agent->status != "done" && agent->status != "complete") {
                agent->status = "paused";
            }
        }
    }

    auto reopen_non_passing_validation = [&](std::string validation_feedback,
                                             std::string detail) {
        const std::string trimmed_feedback = trimCopy(validation_feedback);
        if (trimmed_feedback.empty()) {
            return false;
        }

        const ValidationVerdict verdict = parseValidationVerdict(trimmed_feedback);
        if (verdict == ValidationVerdict::Pass ||
            verdict == ValidationVerdict::PassWithNotes) {
            return false;
        }

        std::string rework_agent;
        if (wf.run_mode == TeamRunMode::Full) {
            rework_agent = trimCopy(wf.synthesis_agent_id);
            if (rework_agent.empty()) {
                rework_agent = "erasmus";
            }
            wf.phase = Phase::Synthesis;
        } else {
            rework_agent = trimCopy(wf.simple_execution_agent);
            if (rework_agent.empty()) {
                rework_agent = trimCopy(wf.synthesis_agent_id);
            }
            if (rework_agent.empty()) {
                rework_agent = "erasmus";
            }
            wf.phase = Phase::Execution;
            wf.worker_finished[rework_agent] = false;
        }

        const std::string previous_result =
            (wf.run_mode == TeamRunMode::Full || trimCopy(wf.synthesis_result).empty())
                ? wf.synthesis_result
                : (wf.last_completed_response.contains(rework_agent)
                       ? wf.last_completed_response.at(rework_agent)
                       : wf.synthesis_result);
        wf.validation_result.clear();
        wf.oversight_round = 0;
        wf.pending_agent_resumes.erase(rework_agent);

        PendingResume resume;
        resume.prompt = buildValidationReworkPrompt(wf, rework_agent, previous_result, trimmed_feedback);
        resume.tag = "validation-rework-" + rework_agent;
        resume.detail = std::move(detail);
        resume.automatic_retry = true;
        resume.queued_tick = context.current_tick_ms;
        resume.next_retry_tick = 0;
        wf.pending_agent_resumes[rework_agent] = std::move(resume);

        if (TreeAgent* agent = findTreeAgentMutable(wf.tree_agents, rework_agent)) {
            agent->status = "paused";
        }
        const std::string peer_id = rework_agent == "erasmus" ? "fenrus" : "erasmus";
        if (TreeAgent* peer = findTreeAgentMutable(wf.tree_agents, peer_id)) {
            peer->status = wf.run_mode == TeamRunMode::Full || wf.run_mode == TeamRunMode::Simple
                ? "supervising"
                : "waiting";
        }
        result.normalized_phase_on_restore = true;
        return true;
    };

    if (reopen_non_passing_validation(
            wf.validation_result,
            "Restored validation did not contain an explicit passing verdict.")) {
        return result;
    }

    auto reopen_ambiguous_completed_validation = [&]() {
        if (wf.phase != Phase::Complete || !trimCopy(wf.validation_result).empty()) {
            return false;
        }

        std::string reviewer_id = trimCopy(wf.validation_agent_id);
        if (reviewer_id.empty()) {
            reviewer_id = "fenrus";
        }
        auto review_it = wf.last_completed_response.find(reviewer_id);
        if (review_it == wf.last_completed_response.end()) {
            return false;
        }

        const std::string review_text = trimCopy(review_it->second);
        if (review_text.empty()) {
            return false;
        }

        return reopen_non_passing_validation(
            review_text,
            "Restored completion lacked an explicit passing validation verdict.");
    };

    if (reopen_ambiguous_completed_validation()) {
        return result;
    }

    if (wf.run_mode == TeamRunMode::Full &&
        wf.workers_launched &&
        (wf.phase == Phase::Synthesis || wf.phase == Phase::Validation)) {
        int completed_workers = 0;
        for (const auto& worker_id : workerIdsForCount(wf.active_worker_count)) {
            if (wf.worker_finished[worker_id]) {
                ++completed_workers;
            }
        }
        wf.workers_done = completed_workers;

        bool has_open_execution_work = wf.workers_done < wf.active_worker_count;
        if (!has_open_execution_work) {
            for (const auto& [subject_id, _] : wf.completion_review_states) {
                if (!wf.worker_finished[subject_id]) {
                    has_open_execution_work = true;
                    break;
                }
            }
        }
        if (has_open_execution_work) {
            wf.synthesis_result.clear();
            wf.validation_result.clear();
            wf.phase = Phase::Execution;
            wf.oversight_round = 0;
            result.normalized_phase_on_restore = true;
        }
    }

    if (wf.phase == Phase::Validation &&
        !wf.validation_result.empty() &&
        wf.pending_agent_resumes.empty() &&
        parseValidationVerdict(wf.validation_result) != ValidationVerdict::Unknown &&
        parseValidationVerdict(wf.validation_result) != ValidationVerdict::Fail) {
        wf.phase = Phase::Complete;
        wf.oversight_round = 0;
        for (TreeAgent& agent : wf.tree_agents) {
            if (agent.role != "leader") {
                continue;
            }
            if (agent.status == "done" || agent.status == "complete") {
                continue;
            }
            agent.status = "complete";
        }
        result.normalized_phase_on_restore = true;
    }

    if (wf.phase == Phase::Complete &&
        !wf.validation_result.empty() &&
        context.parse_validation_follow_up_task &&
        context.ensure_validation_follow_up_indicator) {
        result.restored_follow_up_task =
            context.parse_validation_follow_up_task(wf.validation_result);
        wf.validation_result = context.ensure_validation_follow_up_indicator(
            std::move(wf.validation_result),
            result.restored_follow_up_task);
    }

    repairRestoredPlannedWorkersInTree(wf);
    normalizeRestoredPlanningGateState(wf);
    return result;
}

SessionRestoreService::RestoreRepairResult SessionRestoreService::repairRestoredRuntimeState(
    const RestoreRepairContext& context) const {
    RestoreRepairResult result;

    if (trimCopy(context.wf.erasmus_plan).empty() && context.wf.phase == Phase::Planning) {
        std::string best_plan;
        for (runtime::Session* session : context.host.allSessions()) {
            if (!session) {
                continue;
            }
            const auto snapshot = session->snapshot();
            if (snapshot.output_buffer.size() < 200) {
                continue;
            }
            const std::string base_id = context.resolve_agent_id_for_session
                ? context.resolve_agent_id_for_session(std::string(session->id()))
                : std::string(session->id());
            if (base_id != "erasmus") {
                continue;
            }

            std::string current_block;
            std::istringstream stream(snapshot.output_buffer);
            std::string line;
            while (std::getline(stream, line)) {
                if (startsWith(line, "[Claude] tool:") || startsWith(line, "[Team App]")) {
                    if (current_block.size() > best_plan.size()) {
                        best_plan = current_block;
                    }
                    current_block.clear();
                } else {
                    if (!current_block.empty()) {
                        current_block += '\n';
                    }
                    current_block += line;
                }
            }
            if (current_block.size() > best_plan.size()) {
                best_plan = current_block;
            }
        }

        while (true) {
            const auto pos = best_plan.rfind("[Claude] tool:");
            if (pos == std::string::npos) {
                break;
            }
            best_plan.erase(pos);
        }
        best_plan = trimCopy(best_plan);
        if (best_plan.size() > 200) {
            context.wf.erasmus_plan = best_plan;
            context.wf.erasmus_history = best_plan;
            context.wf.plan_review_pending = true;
            context.wf.pending_agent_resumes.erase("erasmus");
            if (TreeAgent* agent = findTreeAgentMutable(context.wf.tree_agents, "erasmus")) {
                agent->status = context.leader_baseline_status
                    ? context.leader_baseline_status("erasmus")
                    : std::string("working");
            }
            result.recovered_erasmus_plan = std::move(best_plan);
        }
    }

    for (runtime::Session* session : context.host.allSessions()) {
        if (!session) {
            continue;
        }
        const auto snapshot = session->snapshot();
        if (snapshot.status == runtime::SessionStatus::Running &&
            !snapshot.has_live_process &&
            !snapshot.awaiting_response &&
            !snapshot.has_finished_run) {
            session->markStatus(runtime::SessionStatus::Done);
            session->markCompletionHandled(true);
            ++result.normalized_stale_sessions;
        }
    }

    return result;
}

void SessionRestoreService::refreshRecentRestoreEntries(RefreshContext context) const {
    context.wf.recent_restore_entries.clear();
    context.wf.recent_restore_entries_refresh_tick = monotonicTickMs();

    const auto entry_from_state_file = [&](const std::filesystem::path& state_path)
        -> std::optional<RecentRestoreEntry> {
        repairMissingRestoreMainFile(state_path, nullptr);
        std::ifstream input(state_path, std::ios::binary);
        if (!input) {
            return std::nullopt;
        }
        try {
            json state = json::parse(
                std::string((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>()));
            const json* payload_sidecars =
                state.contains("payload_sidecars") && state["payload_sidecars"].is_object()
                    ? &state["payload_sidecars"]
                    : nullptr;
            auto runtime_payload =
                loadNamedRestoreSidecar(state_path, payload_sidecars, "runtime_liveness_payload");
            if (!runtime_payload.has_value()) {
                runtime_payload =
                    loadNamedRestoreSidecar(state_path, payload_sidecars, "runtime_payload");
            }
            if (runtime_payload.has_value() && runtime_payload->is_object()) {
                mergeRuntimeLivenessPayload(state, *runtime_payload);
            }
            RecentRestoreEntry entry;
            entry.state_path = state_path;
            const std::string default_run_dir =
                wideToUtf8Portable(state_path.parent_path().wstring());
            entry.run_dir =
                std::filesystem::u8path(state.value("run_artifact_dir", default_run_dir));
            entry.session_id = state.value("session_id", std::string{});
            entry.session_title = state.value("session_title", std::string{});
            entry.task_excerpt = tailExcerpt(state.value("current_task", std::string{}), 180);
            entry.phase = state.value("phase", std::string{});
            entry.saved_at = state.value("saved_at", std::string{});
            entry.project_path = state.value("target_project_path", std::string{});
            entry.session_pid = state.value("session_pid", static_cast<unsigned int>(0));
            entry.shutdown_state = classifyPersistedShutdownState(
                state.value("shutdown_state", std::string{}),
                state.value("shutdown_snapshot", false),
                entry.session_pid);
            return entry;
        } catch (...) {
            return std::nullopt;
        }
    };

    const auto entry_from_json = [&](const json& item) -> std::optional<RecentRestoreEntry> {
        if (!item.is_object()) {
            return std::nullopt;
        }
        RecentRestoreEntry entry;
        entry.state_path = std::filesystem::u8path(item.value("state_path", std::string{}));
        entry.run_dir = std::filesystem::u8path(item.value("run_dir", std::string{}));
        entry.session_id = item.value("session_id", std::string{});
        entry.session_title = item.value("session_title", std::string{});
        entry.task_excerpt = item.value("task_excerpt", std::string{});
        entry.phase = item.value("phase", std::string{});
        entry.saved_at = item.value("saved_at", std::string{});
        entry.project_path = item.value("project_path", std::string{});
        entry.session_pid = item.value("session_pid", static_cast<unsigned int>(0));
        entry.shutdown_state = classifyPersistedShutdownState(
            item.value("shutdown_state", std::string{}),
            item.value("shutdown_snapshot", false),
            entry.session_pid);
        if (!entry.session_id.empty()) {
            const auto archived_state_path = archivedRestoreStatePathForSession(entry.session_id);
            std::error_code archived_ec;
            if (std::filesystem::exists(archived_state_path, archived_ec)) {
                entry.state_path = archived_state_path;
                entry.run_dir = archived_state_path.parent_path();
            }
        }
        if (entry.state_path.empty()) {
            return std::nullopt;
        }
        repairMissingRestoreMainFile(entry.state_path, &entry);
        if (entry.session_title.empty() || entry.saved_at.empty() ||
            entry.phase.empty() || entry.project_path.empty() || entry.run_dir.empty()) {
            if (auto refreshed = entry_from_state_file(entry.state_path)) {
                if (refreshed->session_title.empty()) {
                    refreshed->session_title = entry.session_title;
                }
                if (refreshed->task_excerpt.empty()) {
                    refreshed->task_excerpt = entry.task_excerpt;
                }
                if (refreshed->phase.empty()) {
                    refreshed->phase = entry.phase;
                }
                if (refreshed->saved_at.empty()) {
                    refreshed->saved_at = entry.saved_at;
                }
                if (refreshed->project_path.empty()) {
                    refreshed->project_path = entry.project_path;
                }
                if (refreshed->run_dir.empty()) {
                    refreshed->run_dir = entry.run_dir;
                }
                if (refreshed->session_id.empty()) {
                    refreshed->session_id = entry.session_id;
                }
                return refreshed;
            }
        }
        return entry;
    };

    const auto append_if_valid = [&](const RecentRestoreEntry& candidate,
                                     std::set<std::string>& seen_paths,
                                     std::map<std::string, size_t>& seen_sessions) {
        std::error_code ec;
        if (candidate.state_path.empty() || !std::filesystem::exists(candidate.state_path, ec)) {
            return;
        }
        if (!seen_paths.insert(normalizedPathKeyPortable(candidate.state_path)).second) {
            return;
        }
        RecentRestoreEntry entry = candidate;
        if (entry.session_title.empty() && context.derive_session_title) {
            entry.session_title = context.derive_session_title(entry.task_excerpt, entry.project_path);
        }
        if (entry.run_dir.empty()) {
            entry.run_dir = entry.state_path.parent_path();
        }
        if (!entry.session_id.empty()) {
            if (auto it = seen_sessions.find(entry.session_id); it != seen_sessions.end()) {
                if (entry.saved_at > context.wf.recent_restore_entries[it->second].saved_at) {
                    context.wf.recent_restore_entries[it->second] = std::move(entry);
                }
                return;
            }
        }
        const size_t index = context.wf.recent_restore_entries.size();
        context.wf.recent_restore_entries.push_back(std::move(entry));
        if (!context.wf.recent_restore_entries.back().session_id.empty()) {
            seen_sessions[context.wf.recent_restore_entries.back().session_id] = index;
        }
    };

    std::set<std::string> seen_paths;
    std::map<std::string, size_t> seen_sessions;
    bool index_loaded = false;
    const std::filesystem::path index_path = sharedRecentSessionIndexPath();
    std::ifstream input(index_path, std::ios::binary);
    if (input) {
        try {
            const json entries = json::parse(
                std::string((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>()));
            if (entries.is_array()) {
                index_loaded = true;
                for (const auto& item : entries) {
                    if (auto entry = entry_from_json(item)) {
                        append_if_valid(*entry, seen_paths, seen_sessions);
                    }
                }
            }
        } catch (...) {
        }
    }

    if (context.wf.recent_restore_entries.empty() &&
        !context.recent_restore_fallback_scanned) {
        context.recent_restore_fallback_scanned = true;
        for (const auto& root : recentSessionDiscoveryRoots()) {
            std::error_code ec;
            if (root.empty() || !std::filesystem::exists(root, ec)) {
                continue;
            }
            for (std::filesystem::directory_iterator it(
                     root,
                     std::filesystem::directory_options::skip_permission_denied,
                     ec), end;
                 it != end;
                 it.increment(ec)) {
                if (ec) {
                    ec.clear();
                    continue;
                }
                if (!it->is_directory(ec)) {
                    if (ec) {
                        ec.clear();
                    }
                    continue;
                }
                for (const auto& candidate :
                     {it->path() / kRestoreStateFileName, it->path() / "runs" / kRestoreStateFileName}) {
                    std::error_code candidate_ec;
                    if (!std::filesystem::exists(candidate, candidate_ec)) {
                        continue;
                    }
                    if (auto entry = entry_from_state_file(candidate)) {
                        append_if_valid(*entry, seen_paths, seen_sessions);
                    }
                }
            }
        }
    }

    std::sort(context.wf.recent_restore_entries.begin(),
              context.wf.recent_restore_entries.end(),
              [](const RecentRestoreEntry& lhs, const RecentRestoreEntry& rhs) {
                  return lhs.saved_at > rhs.saved_at;
              });
    if (context.wf.recent_restore_entries.size() > kMaxRecentRestoreSessions) {
        context.wf.recent_restore_entries.resize(kMaxRecentRestoreSessions);
    }
}

std::optional<RecentRestoreEntry> SessionRestoreService::findRestoreEntry(
    std::string_view selector) const {
    const std::string trimmed = trimCopy(std::string(selector));
    if (trimmed.empty()) {
        return std::nullopt;
    }

    const auto entry_from_state_file =
        [&](const std::filesystem::path& state_path) -> std::optional<RecentRestoreEntry> {
        if (state_path.empty()) {
            return std::nullopt;
        }
        repairMissingRestoreMainFile(state_path, nullptr);
        std::ifstream input(state_path, std::ios::binary);
        if (!input) {
            return std::nullopt;
        }
        try {
            json state = json::parse(
                std::string((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>()));
            const json* payload_sidecars =
                state.contains("payload_sidecars") && state["payload_sidecars"].is_object()
                    ? &state["payload_sidecars"]
                    : nullptr;
            auto runtime_payload =
                loadNamedRestoreSidecar(state_path, payload_sidecars, "runtime_liveness_payload");
            if (!runtime_payload.has_value()) {
                runtime_payload =
                    loadNamedRestoreSidecar(state_path, payload_sidecars, "runtime_payload");
            }
            if (runtime_payload.has_value() && runtime_payload->is_object()) {
                mergeRuntimeLivenessPayload(state, *runtime_payload);
            }
            RecentRestoreEntry entry;
            entry.state_path = state_path;
            const std::string default_run_dir =
                wideToUtf8Portable(state_path.parent_path().wstring());
            entry.run_dir =
                std::filesystem::u8path(state.value("run_artifact_dir", default_run_dir));
            entry.session_id = state.value("session_id", std::string{});
            entry.session_title = state.value("session_title", std::string{});
            entry.task_excerpt = tailExcerpt(state.value("current_task", std::string{}), 180);
            entry.phase = state.value("phase", std::string{});
            entry.saved_at = state.value("saved_at", std::string{});
            entry.project_path = state.value("target_project_path", std::string{});
            entry.session_pid = state.value("session_pid", static_cast<unsigned int>(0));
            entry.shutdown_state = classifyPersistedShutdownState(
                state.value("shutdown_state", std::string{}),
                state.value("shutdown_snapshot", false),
                entry.session_pid);
            return entry;
        } catch (...) {
            return std::nullopt;
        }
    };

    const auto append_candidate =
        [&](std::optional<RecentRestoreEntry> candidate,
            std::optional<RecentRestoreEntry>& best_match) {
            if (!candidate.has_value()) {
                return;
            }
            if (candidate->session_id != trimmed) {
                return;
            }
            if (!best_match.has_value() || candidate->saved_at > best_match->saved_at) {
                best_match = std::move(candidate);
            }
        };

    std::optional<RecentRestoreEntry> best_match;
    const auto exact_archived_path = archivedRestoreStatePathForSession(trimmed);
    std::error_code ec;
    if (std::filesystem::exists(exact_archived_path, ec)) {
        append_candidate(entry_from_state_file(exact_archived_path), best_match);
        if (best_match.has_value()) {
            return best_match;
        }
    }

    {
        std::ifstream input(sharedRecentSessionIndexPath(), std::ios::binary);
        if (input) {
            try {
                const json entries = json::parse(
                    std::string((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>()));
                if (entries.is_array()) {
                    for (const auto& item : entries) {
                        if (!item.is_object()) {
                            continue;
                        }
                        if (item.value("session_id", std::string{}) != trimmed) {
                            continue;
                        }
                        std::filesystem::path state_path =
                            std::filesystem::u8path(item.value("state_path", std::string{}));
                        if (state_path.empty()) {
                            continue;
                        }
                        const auto archived_path =
                            archivedRestoreStatePathForSession(item.value("session_id", std::string{}));
                        std::error_code archived_ec;
                        if (std::filesystem::exists(archived_path, archived_ec)) {
                            state_path = archived_path;
                        }
                        append_candidate(entry_from_state_file(state_path), best_match);
                    }
                }
            } catch (...) {
            }
        }
    }

    for (const auto& root : recentSessionDiscoveryRoots()) {
        std::error_code root_ec;
        if (root.empty() || !std::filesystem::exists(root, root_ec)) {
            continue;
        }
        for (std::filesystem::directory_iterator it(
                 root,
                 std::filesystem::directory_options::skip_permission_denied,
                 root_ec), end;
             it != end;
             it.increment(root_ec)) {
            if (root_ec) {
                root_ec.clear();
                continue;
            }
            if (!it->is_directory(root_ec)) {
                if (root_ec) {
                    root_ec.clear();
                }
                continue;
            }
            for (const auto& candidate_path :
                 {it->path() / kRestoreStateFileName, it->path() / "runs" / kRestoreStateFileName}) {
                std::error_code candidate_ec;
                if (!std::filesystem::exists(candidate_path, candidate_ec)) {
                    continue;
                }
                append_candidate(entry_from_state_file(candidate_path), best_match);
            }
        }
    }

    return best_match;
}

std::filesystem::path SessionRestoreService::resolveRestoreStatePath(
    std::string_view selector) const {
    const std::string normalized_selector = trimCopy(std::string(selector));
    std::filesystem::path path = std::filesystem::u8path(normalized_selector);
    if (path.empty()) {
        return {};
    }
    std::error_code ec;
    path = path.lexically_normal();
    if (std::filesystem::is_directory(path, ec)) {
        return path / kRestoreStateFileName;
    }
    if (std::filesystem::exists(path, ec)) {
        return path;
    }
    if (auto entry = findRestoreEntry(normalized_selector)) {
        return entry->state_path;
    }
    return {};
}

json SessionRestoreService::buildRestorableSessionState(const PersistContext& context,
                                                        bool shutdown_snapshot) const {
    const bool has_meaningful_state =
        !context.wf.current_task_utf8.empty() || !context.wf.tree_agents.empty();
    if (!has_meaningful_state) {
        return json{};
    }

    json state{{"version", 1},
               {"session_id", context.wf.session_id},
               {"session_pid", currentProcessIdPortable()},
               {"saved_at", localTimestampForFilenamePortable()},
               {"shutdown_state", shutdown_snapshot ? "clean" : "running"},
               {"shutdown_snapshot", shutdown_snapshot},
               {"shutdown_reason", context.wf.shutdown_reason},
               {"phase", workflowPhaseLabel(context.wf.phase)},
               {"team_mode", teamRunModeWireValue(context.wf.run_mode)},
               {"current_task", context.wf.current_task_utf8},
               {"session_title", context.wf.session_title},
               {"startup_tick", context.wf.startup_tick},
               {"last_activity_tick", context.wf.last_activity_tick},
               {"last_activity_event", context.wf.last_activity_event},
               {"last_activity_detail", context.wf.last_activity_detail},
               {"recent_result_summary", context.wf.recent_result_summary},
               {"target_project_path", context.wf.target_project_path},
               {"local_environment_note", context.wf.local_environment_note},
               {"chat_input", context.chat_input_text},
               {"terminal_input", context.terminal_input_text},
               {"current_tab", context.current_tab},
               {"current_session_chat_start_index", context.current_session_chat_start_index},
               {"selected_agent_id", context.selected_agent_id},
               {"selected_terminal_agent_id", context.selected_terminal_agent_id},
               {"terminal_show_low_signal", context.terminal_show_low_signal},
               {"workers_launched", context.wf.workers_launched},
               {"active_worker_count", context.wf.active_worker_count},
               {"review_round", context.wf.review_round},
               {"plan_recovery_attempts", context.wf.plan_recovery_attempts},
               {"oversight_round", context.wf.oversight_round},
               {"workers_done", context.wf.workers_done},
               {"workers_errored", context.wf.workers_errored},
               {"plan_review_pending", context.wf.plan_review_pending},
               {"plan_revision_prompt_pending", context.wf.plan_revision_prompt_pending},
               {"erasmus_plan", sanitizeUtf8(context.wf.erasmus_plan)},
               {"erasmus_history", sanitizeUtf8(context.wf.erasmus_history)},
               {"fenrus_history", sanitizeUtf8(context.wf.fenrus_history)},
               {"deferred_follow_up_notes", context.wf.deferred_follow_up_notes},
               {"next_workflow_object_id", context.wf.next_workflow_object_id},
               {"simple_execution_agent", context.wf.simple_execution_agent},
               {"simple_supervisor_agent", context.wf.simple_supervisor_agent},
               {"project_scan_status", context.wf.project_scan_status},
               {"project_scan_error", context.wf.project_scan_error},
               {"project_summary", sanitizeUtf8(context.wf.project_summary)},
               {"synthesis_result", sanitizeUtf8(context.wf.synthesis_result)},
               {"validation_result", sanitizeUtf8(context.wf.validation_result)},
               {"synthesis_agent_id", context.wf.synthesis_agent_id},
               {"validation_agent_id", context.wf.validation_agent_id},
               {"mcp_status", context.wf.mcp_status},
               {"mcp_detail", context.wf.mcp_detail},
               {"trust_status", context.wf.trust_status},
               {"pending_trust_project", context.wf.pending_trust_project},
               {"codex_mcp_ready", context.wf.codex_mcp_ready},
               {"network_available", context.wf.network_available},
               {"network_probe_failures", context.wf.network_probe_failures},
               {"default_profile", context.launch_profile_to_json(context.default_profile)},
               {"fenrus_launcher_selection",
                context.fenrus_launcher_override
                    ? launchPresetNameLocal(*context.fenrus_launcher_override)
                    : std::string("default")},
               {"fenrus_launcher_follows_shared_profile",
                context.fenrus_launcher_follows_shared_profile},
               {"run_artifact_dir", utf8PathString(context.run_artifact_dir)},
               {"restore_state_path", utf8PathString(context.restore_state_path)},
               {"token_metrics",
                json{{"total_agent_calls", context.wf.token_metrics.total_agent_calls},
                     {"preprocessed_calls", context.wf.token_metrics.preprocessed_calls},
                     {"local_llm_calls", context.wf.token_metrics.local_llm_calls},
                     {"fallback_count", context.wf.token_metrics.fallback_count},
                     {"estimated_tokens_saved", context.wf.token_metrics.estimated_tokens_saved},
                     {"interactive_sessions", context.wf.token_metrics.interactive_sessions},
                     {"subworker_light_model_launches",
                      context.wf.token_metrics.subworker_light_model_launches},
                     {"subworker_strong_model_launches",
                      context.wf.token_metrics.subworker_strong_model_launches},
                     {"subworker_escalations",
                      context.wf.token_metrics.subworker_escalations}}}};

    {
        std::lock_guard lock(context.chat_mutex);
        json chat = json::array();
        for (const auto& line : context.wf.chat_lines) {
            chat.push_back(chatLineToJson(line));
        }
        state["chat_lines"] = chat;
    }

    json tree = json::array();
    for (const auto& agent : context.wf.tree_agents) {
        tree.push_back(treeAgentToJson(agent));
    }
    state["tree_agents"] = tree;

    json overrides = json::object();
    for (const auto& [agent_id, profile] : context.agent_overrides) {
        overrides[agent_id] = context.launch_profile_to_json(profile);
    }
    state["agent_overrides"] = overrides;

    json worker_finished = json::object();
    for (const auto& [agent_id, done] : context.wf.worker_finished) {
        worker_finished[agent_id] = done;
    }
    state["worker_finished"] = worker_finished;

    json last_completed = json::object();
    for (const auto& [agent_id, response] : context.wf.last_completed_response) {
        last_completed[agent_id] = response;
    }
    state["last_completed_response"] = last_completed;

    json worker_subplans = json::object();
    for (const auto& [agent_id, subplan] : context.wf.worker_subplan_states) {
        worker_subplans[agent_id] = workerSubplanStateToJson(subplan);
    }
    state["worker_subplan_states"] = worker_subplans;

    json completion_reviews = json::object();
    for (const auto& [agent_id, review] : context.wf.completion_review_states) {
        completion_reviews[agent_id] = completionReviewStateToJson(review);
    }
    state["completion_review_states"] = completion_reviews;

    json follow_up_items = json::object();
    for (const auto& [item_id, item] : context.wf.follow_up_items) {
        follow_up_items[item_id] = followUpItemToJson(item);
    }
    state["follow_up_items"] = follow_up_items;

    json interventions = json::object();
    for (const auto& [item_id, intervention] : context.wf.interventions) {
        interventions[item_id] = interventionToJson(intervention);
    }
    state["interventions"] = interventions;

    if (context.wf.active_plan_draft.has_value()) {
        state["active_plan_draft"] = planDraftToJson(*context.wf.active_plan_draft);
    } else {
        state["active_plan_draft"] = nullptr;
    }

    json workstreams = json::object();
    for (const auto& [workstream_id, workstream] : context.wf.workstreams) {
        workstreams[workstream_id] = workstreamToJson(workstream);
    }
    state["workstreams"] = workstreams;

    json task_nodes = json::object();
    for (const auto& [task_id, task] : context.wf.task_nodes) {
        task_nodes[task_id] = taskNodeToJson(task);
    }
    state["task_nodes"] = task_nodes;

    json review_gates = json::object();
    for (const auto& [gate_id, gate] : context.wf.review_gates) {
        review_gates[gate_id] = reviewGateToJson(gate);
    }
    state["review_gates"] = review_gates;
    state["inspection_state"] = runInspectionStateToJson(context.wf.inspection_state);

    json redirects_without_progress = json::object();
    for (const auto& [agent_id, count] : context.wf.worker_redirects_without_progress) {
        redirects_without_progress[agent_id] = count;
    }
    state["worker_redirects_without_progress"] = redirects_without_progress;

    json redirect_progress_markers = json::object();
    for (const auto& [agent_id, marker] : context.wf.worker_progress_marker_at_redirect) {
        redirect_progress_markers[agent_id] = sanitizeUtf8(marker);
    }
    state["worker_progress_marker_at_redirect"] = redirect_progress_markers;

    json transcript_sizes = json::object();
    for (const auto& [agent_id, size] : context.wf.worker_transcript_size_at_redirect) {
        transcript_sizes[agent_id] = size;
    }
    state["worker_transcript_size_at_redirect"] = transcript_sizes;

    json last_redirects = json::object();
    for (const auto& [agent_id, text] : context.wf.worker_last_redirect_instruction) {
        last_redirects[agent_id] = text;
    }
    state["worker_last_redirect_instruction"] = last_redirects;

    json leader_sizes = json::object();
    for (const auto& [agent_id, size] : context.wf.leader_transcript_size_at_note) {
        leader_sizes[agent_id] = size;
    }
    state["leader_transcript_size_at_note"] = leader_sizes;

    json leader_notes = json::object();
    for (const auto& [agent_id, text] : context.wf.leader_last_peer_note) {
        leader_notes[agent_id] = text;
    }
    state["leader_last_peer_note"] = leader_notes;

    json erana_advice = json::object();
    for (const auto& [scope, text] : context.wf.erana_advice_by_scope) {
        erana_advice[scope] = text;
    }
    state["erana_advice_by_scope"] = erana_advice;

    json pending = json::object();
    for (const auto& [agent_id, item] : context.wf.pending_agent_resumes) {
        pending[agent_id] = json{{"prompt", item.prompt},
                                 {"tag", item.tag},
                                 {"detail", item.detail},
                                 {"wait_for_network", item.wait_for_network},
                                 {"automatic_retry", item.automatic_retry},
                                 {"resume_attempts", item.resume_attempts},
                                 {"queued_tick", item.queued_tick},
                                 {"next_retry_tick", item.next_retry_tick}};
    }

    json legacy_prompt_processes = json::object();
    for (const auto& [proc_id, tag] : context.wf.legacy_prompt_tags) {
        auto agent_it = context.wf.legacy_prompt_agents.find(proc_id);
        auto prompt_it = context.wf.legacy_prompt_bodies.find(proc_id);
        if (agent_it == context.wf.legacy_prompt_agents.end() ||
            prompt_it == context.wf.legacy_prompt_bodies.end()) {
            continue;
        }
        if (tag.empty() || agent_it->second.empty() || prompt_it->second.empty()) {
            continue;
        }
        legacy_prompt_processes[proc_id] = json{{"agent_id", agent_it->second},
                                                {"tag", tag},
                                                {"prompt", prompt_it->second}};
    }
    state["legacy_prompt_processes"] = legacy_prompt_processes;

    json processes = json::array();
    for (runtime::Session* session : context.host.allSessions()) {
        if (!session) {
            continue;
        }
        json session_state = session->snapshotState();
        if (!isRestorableRuntimeSessionState(session_state)) {
            continue;
        }
        const std::string base_id =
            context.resolve_agent_id_for_session
                ? context.resolve_agent_id_for_session(session->id())
                : std::string(session->id());
        if (!pending.contains(base_id)) {
            if (session_state.contains("current_run_task") &&
                session_state["current_run_task"].is_object()) {
                const auto& task = session_state["current_run_task"];
                pending[base_id] = json{{"prompt", task.value("prompt", std::string{})},
                                        {"tag", task.value("tag", std::string{})},
                                        {"detail",
                                         "This Codex turn was interrupted when Team App closed. Restore and continue this step."},
                                        {"wait_for_network", false},
                                        {"automatic_retry", true},
                                        {"resume_attempts", 0},
                                        {"queued_tick", monotonicTickMs()},
                                        {"next_retry_tick", 0}};
            } else if (session_state.contains("failed_run") &&
                       session_state["failed_run"].is_object()) {
                const auto& failed = session_state["failed_run"];
                pending[base_id] = json{{"prompt", failed.value("prompt", std::string{})},
                                        {"tag", failed.value("tag", std::string{})},
                                        {"detail", failed.value("detail", std::string{})},
                                        {"wait_for_network", false},
                                        {"automatic_retry",
                                         !looksLikeProviderCapacityFailure(
                                             failed.value("detail", std::string{})) &&
                                             failed.value("likely_transient", false)},
                                        {"resume_attempts", 0},
                                        {"queued_tick", monotonicTickMs()},
                                        {"next_retry_tick", 0}};
            } else if (session->transport() == runtime::SessionTransport::LegacyPipe) {
                auto tag_it = context.wf.legacy_prompt_tags.find(std::string(session->id()));
                auto agent_it = context.wf.legacy_prompt_agents.find(std::string(session->id()));
                auto prompt_it = context.wf.legacy_prompt_bodies.find(std::string(session->id()));
                if (tag_it != context.wf.legacy_prompt_tags.end() &&
                    agent_it != context.wf.legacy_prompt_agents.end() &&
                    prompt_it != context.wf.legacy_prompt_bodies.end() &&
                    !tag_it->second.empty() && !prompt_it->second.empty() &&
                    agent_it->second == base_id) {
                    pending[base_id] = json{{"prompt", prompt_it->second},
                                            {"tag", tag_it->second},
                                            {"detail",
                                             "This legacy turn was interrupted when Team App closed. Continue to rerun this step."},
                                            {"wait_for_network", false},
                                            {"automatic_retry", false},
                                            {"resume_attempts", 0},
                                            {"queued_tick", monotonicTickMs()},
                                            {"next_retry_tick", 0}};
                }
            }
        }
        processes.push_back(std::move(session_state));
    }
    state["pending_agent_resumes"] = pending;
    state["processes"] = processes;
    return sanitizeJsonForDump(state);
}

void SessionRestoreService::writeRestorableSessionState(const PersistWriteContext& context,
                                                        const nlohmann::json& state,
                                                        bool shutdown_snapshot) const {
    if (context.restore_state_path.empty()) {
        return;
    }
    const std::filesystem::path archived_state_path =
        archivedRestoreStatePathForSession(context.wf.session_id);
    const std::filesystem::path archived_run_dir = archived_state_path.parent_path();

    const auto recent_index_path = sharedRecentSessionIndexPath();
    const auto write_recent_index = [&](const json& entries) {
        writeJsonAtomic(recent_index_path, entries, -1);
    };

    const auto load_recent_index = [&]() -> json {
        std::ifstream input(recent_index_path, std::ios::binary);
        if (!input) {
            return json::array();
        }
        try {
            json parsed = json::parse(
                std::string((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>()));
            return parsed.is_array() ? parsed : json::array();
        } catch (...) {
            return json::array();
        }
    };

    if (state.is_null() || state.empty()) {
        std::error_code ec;
        std::filesystem::remove(context.restore_state_path, ec);
        std::filesystem::remove(archived_state_path, ec);
        for (const char* key : {"summary_payload",
                                "runtime_liveness_payload",
                                "ui_state_payload",
                                "pending_resumes_payload",
                                "chat_lines",
                                "tree_agents",
                                "processes"}) {
            removeIfExists(restoreSidecarPath(context.restore_state_path, key));
            removeIfExists(restoreSidecarPath(archived_state_path, key));
        }
        if (!archived_run_dir.empty()) {
            std::filesystem::remove_all(archived_run_dir, ec);
        }
        json entries = load_recent_index();
        json kept = json::array();
        for (const auto& item : entries) {
            if (item.value("session_id", std::string{}) == context.wf.session_id) {
                continue;
            }
            kept.push_back(item);
        }
        write_recent_index(kept);
        return;
    }

    json runtime_liveness_payload = json::object();
    const auto write_restore_bundle = [&](const std::filesystem::path& target_state_path) {
        json main_state = state;
        json sidecars = json::object();

        // Keep the hot liveness flags anchored to the live workflow snapshot even if
        // an upstream state transform omitted them from the serialized object.
        main_state["plan_review_pending"] = context.wf.plan_review_pending;
        main_state["plan_revision_prompt_pending"] = context.wf.plan_revision_prompt_pending;

        const auto move_sidecar_payload = [&](std::string_view key) -> json {
            json payload = json();
            auto it = main_state.find(std::string(key));
            if (it != main_state.end()) {
                payload = *it;
                main_state.erase(it);
            }
            return payload;
        };

        const auto persist_sidecar = [&](std::string_view key, const json& payload) {
            const auto path = restoreSidecarPath(target_state_path, key);
            if ((payload.is_array() && payload.empty()) ||
                (payload.is_object() && payload.empty()) ||
                payload.is_null()) {
                removeIfExists(path);
                return;
            }
            writeJsonAtomic(path, payload, -1);
            attachSidecarRef(sidecars, key, path, payload);
        };

        json summary_payload = json::object();
        for (const char* key : {"project_summary", "synthesis_result", "validation_result",
                                "recent_result_summary"}) {
            auto it = main_state.find(key);
            if (it == main_state.end()) {
                continue;
            }
            if (it->is_string() && trimCopy(it->get<std::string>()).empty()) {
                continue;
            }
            summary_payload[key] = *it;
            main_state.erase(it);
        }
        if (!summary_payload.empty()) {
            const auto path = restoreSidecarPath(target_state_path, "summary_payload");
            writeJsonAtomic(path, summary_payload, -1);
            attachSidecarRef(sidecars, "summary_payload", path, summary_payload);
        } else {
            removeIfExists(restoreSidecarPath(target_state_path, "summary_payload"));
        }

        runtime_liveness_payload = json::object();
        for (const char* key : {"session_pid",
                                "saved_at",
                                "shutdown_state",
                                "shutdown_snapshot",
                                "shutdown_reason",
                                "startup_tick",
                                "last_activity_tick",
                                "last_activity_event",
                                "last_activity_detail",
                                "workers_launched",
                                "active_worker_count",
                                "review_round",
                                "plan_recovery_attempts",
                                "oversight_round",
                                "workers_done",
                                "workers_errored",
                                "plan_review_pending",
                                "plan_revision_prompt_pending"}) {
            auto it = main_state.find(key);
            if (it == main_state.end()) {
                continue;
            }
            runtime_liveness_payload[key] = *it;
            main_state.erase(it);
        }
        const std::string persisted_phase = workflowPhaseLabel(context.wf.phase);
        main_state["phase"] = persisted_phase;
        runtime_liveness_payload["phase"] = persisted_phase;
        if (!runtime_liveness_payload.empty()) {
            const auto path = restoreSidecarPath(target_state_path, "runtime_liveness_payload");
            writeJsonAtomic(path, runtime_liveness_payload, -1);
            attachSidecarRef(sidecars, "runtime_liveness_payload", path, runtime_liveness_payload);
        } else {
            removeIfExists(restoreSidecarPath(target_state_path, "runtime_liveness_payload"));
        }

        json ui_state_payload = json::object();
        for (const char* key : {"chat_input",
                                "terminal_input",
                                "current_tab",
                                "current_session_chat_start_index",
                                "selected_agent_id",
                                "selected_terminal_agent_id",
                                "terminal_show_low_signal"}) {
            auto it = main_state.find(key);
            if (it == main_state.end()) {
                continue;
            }
            ui_state_payload[key] = *it;
            main_state.erase(it);
        }
        if (!ui_state_payload.empty()) {
            const auto path = restoreSidecarPath(target_state_path, "ui_state_payload");
            writeJsonAtomic(path, ui_state_payload, -1);
            attachSidecarRef(sidecars, "ui_state_payload", path, ui_state_payload);
        } else {
            removeIfExists(restoreSidecarPath(target_state_path, "ui_state_payload"));
        }

        json pending_resumes_payload = json::object();
        for (const char* key : {"pending_agent_resumes"}) {
            auto it = main_state.find(key);
            if (it == main_state.end()) {
                continue;
            }
            pending_resumes_payload[key] = *it;
            main_state.erase(it);
        }
        if (!pending_resumes_payload.empty()) {
            const auto path = restoreSidecarPath(target_state_path, "pending_resumes_payload");
            writeJsonAtomic(path, pending_resumes_payload, -1);
            attachSidecarRef(sidecars, "pending_resumes_payload", path, pending_resumes_payload);
        } else {
            removeIfExists(restoreSidecarPath(target_state_path, "pending_resumes_payload"));
        }

        removeIfExists(restoreSidecarPath(target_state_path, "runtime_payload"));

        persist_sidecar("chat_lines", move_sidecar_payload("chat_lines"));
        persist_sidecar("tree_agents", move_sidecar_payload("tree_agents"));
        persist_sidecar("processes", move_sidecar_payload("processes"));

        if (!sidecars.empty()) {
            main_state["payload_sidecars"] = std::move(sidecars);
        } else {
            main_state.erase("payload_sidecars");
        }

        std::error_code ec;
        std::filesystem::create_directories(target_state_path.parent_path(), ec);
        writeJsonAtomic(target_state_path, main_state, 2);
    };

    write_restore_bundle(context.restore_state_path);
    if (archived_state_path != context.restore_state_path) {
        write_restore_bundle(archived_state_path);
    }

    json entries = load_recent_index();
    json kept = json::array();
    std::error_code ec;
    for (const auto& item : entries) {
        if (item.value("session_id", std::string{}) == context.wf.session_id) {
            continue;
        }
        const std::filesystem::path item_state =
            std::filesystem::u8path(item.value("state_path", std::string{}));
        if (!item_state.empty() && std::filesystem::exists(item_state, ec)) {
            kept.push_back(item);
        }
    }

    kept.push_back(json{{"session_id", context.wf.session_id},
                        {"state_path", utf8PathString(archived_state_path)},
                        {"run_dir", utf8PathString(archived_run_dir)},
                        {"session_title", context.wf.session_title},
                        {"task_excerpt", tailExcerpt(context.wf.current_task_utf8, 180)},
                        {"phase",
                         runtime_liveness_payload.value("phase",
                                                        workflowPhaseLabel(context.wf.phase))},
                        {"saved_at", runtime_liveness_payload.value("saved_at", std::string{})},
                        {"project_path", context.wf.target_project_path},
                        {"session_pid", currentProcessIdPortable()},
                        {"shutdown_state",
                         runtime_liveness_payload.value("shutdown_state", std::string{"running"})}});

    std::sort(kept.begin(), kept.end(), [](const json& lhs, const json& rhs) {
        return lhs.value("saved_at", std::string{}) > rhs.value("saved_at", std::string{});
    });

    while (kept.size() > kMaxRecentRestoreSessions) {
        kept.erase(kept.end() - 1);
    }

    write_recent_index(kept);
}

void SessionRestoreService::persistRestorableSessionState(const PersistContext& context,
                                                          bool shutdown_snapshot) const {
    const json state = buildRestorableSessionState(context, shutdown_snapshot);
    writeRestorableSessionState(
        {.wf = context.wf,
         .run_artifact_dir = context.run_artifact_dir,
         .restore_state_path = context.restore_state_path,
         .phase_label = context.current_phase_label ? context.current_phase_label() : std::string{}},
        state,
        shutdown_snapshot);
}

} // namespace team_app
