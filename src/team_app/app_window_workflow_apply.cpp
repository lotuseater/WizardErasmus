#include "app_window.h"

#include "resources.h"
#include "runtime_api.h"
#include "team_workflow_controller.h"
#include "team_workflow_state.h"

#include <string>
#include <string_view>
#include <vector>
#include <optional>

using namespace team_app;

namespace {

constexpr size_t kMeaningfulSupervisorProgressBytesLocal = 200;

std::wstring displayNameForAgentIdLocal(std::string_view agent_id) {
    const std::string text = team_app::displayNameForAgentIdUtf8(agent_id);
    if (text.empty()) {
        return {};
    }
    int len = MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, nullptr, 0);
    if (len <= 0) {
        return {};
    }
    std::wstring out(static_cast<size_t>(len), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, out.data(), len);
    out.resize(static_cast<size_t>(len - 1));
    return out;
}

} // namespace

bool AppWindow::applyPeerLeaderNote(const std::string& leader_id, const std::string& response) {
    std::optional<std::string> note = parsePeerLeaderNote(response);
    if (!note || note->empty()) {
        return false;
    }

    std::string target_id = peerLeaderId(leader_id);
    if (target_id.empty()) {
        return false;
    }

    std::string normalized_note = normalizeSupervisorInstruction(*note);
    size_t transcript_size = buildAgentTranscript(target_id).size();
    size_t last_size = 0;
    if (auto it = wf_->leader_transcript_size_at_note.find(leader_id); it != wf_->leader_transcript_size_at_note.end()) {
        last_size = it->second;
    }

    bool made_meaningful_progress =
        transcript_size >= last_size + kMeaningfulSupervisorProgressBytesLocal;
    bool note_changed = wf_->leader_last_peer_note[leader_id] != normalized_note;
    if (!made_meaningful_progress && !note_changed) {
        return false;
    }

    std::string peer_prompt =
        "Peer supervision note from " + promptIdentityForAgent(leader_id) + " inside Wizard Team App.\n\n"
        "Do not stop your current work. Adjust your next step to account for this note if it is valid:\n" +
        *note + "\n\n"
        "Current phase: " + currentPhaseLabel() + "\n"
        "Original task:\n" + wf_->current_task_utf8 +
        "\n\nAcknowledge the note briefly, then continue the work appropriate for your current phase.";

    ctrl_.routePromptToAgent(target_id, peer_prompt, false,
        "leader-note-" + leader_id + "-to-" + target_id);
    wf_->leader_transcript_size_at_note[leader_id] = transcript_size;
    wf_->leader_last_peer_note[leader_id] = normalized_note;
    addChatLine(L"System",
        displayNameForAgentIdLocal(leader_id) + L" sent a supervision note to " +
            displayNameForAgentIdLocal(target_id) + L".",
        kDimText);
    return true;
}

void AppWindow::applyDeferredRestoreRepair() {
    if (!session_restore_service_ || !runtime_host_) {
        return;
    }

    const auto restore_repair = session_restore_service_->repairRestoredRuntimeState({
        .wf = *wf_,
        .host = *runtime_host_,
        .resolve_agent_id_for_session = [this](std::string_view process_id) {
            return resolveAgentIdForProcess(std::string(process_id));
        },
        .leader_baseline_status = [this](const std::string& agent_id) {
            return leaderBaselineStatus(agent_id);
        },
    });
    if (!restore_repair.recovered_erasmus_plan.empty()) {
        addChatLine(
            L"Erasmus",
            toWide(restore_repair.recovered_erasmus_plan),
            kErasmusColor,
            true);
        addChatLine(
            L"System",
            L"Recovered Erasmus plan from process output (" +
                std::to_wstring(restore_repair.recovered_erasmus_plan.size()) + L" chars).",
            kDimText);
    }
    if (restore_repair.normalized_stale_sessions > 0) {
        appendRunLogEvent(
            "restore_normalized_stale_sessions",
            std::to_string(restore_repair.normalized_stale_sessions));
    }
}

int AppWindow::applySupervisorDirectivesFromResponse(
    const std::string& supervisor_id,
    const std::string& response,
    std::vector<std::string>* targets) {
    return ctrl_.applySupervisorDirectives(supervisor_id, response, targets);
}
