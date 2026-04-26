// WorkflowDelegate bridge methods for AppWindow.

#include "app_window.h"

#include "agent_process.h"
#include "team_workflow_controller.h"

void AppWindow::spawnWorkers(const std::string& erasmusPlan) {
    ctrl_.spawnWorkers(erasmusPlan);
}

void AppWindow::launchWorkerPlanning(const std::string& worker_id) {
    ctrl_.launchWorkerPlanning(worker_id);
}

void AppWindow::startWorkerSubplanReview(const std::string& worker_id) {
    ctrl_.startWorkerSubplanReview(worker_id);
}

void AppWindow::startCompletionReview(const std::string& subject_id) {
    ctrl_.startCompletionReview(subject_id);
}

bool AppWindow::areAllSubworkersDone(const std::string& worker_id) const {
    return ctrl_.areAllSubworkersDone(worker_id);
}

void AppWindow::onSubworkersDone(const std::string& worker_id) {
    ctrl_.onSubworkersDone(worker_id);
}

void AppWindow::onWorkersDone() {
    ctrl_.onWorkersDone();
}

bool AppWindow::demoteToExecutionPhase(const std::string& reason, const std::wstring& message) {
    return ctrl_.demoteToExecutionPhase(reason, team_app::toUtf8(message));
}

void AppWindow::onSynthesisDone(const std::string& synthesis) {
    ctrl_.onSynthesisDone(synthesis);
}

void AppWindow::updateAgentStatus(const std::string& idPrefix, const std::string& newStatus) {
    ctrl_.updateAgentStatus(idPrefix, newStatus);
}

void AppWindow::launchSimpleExecution() {
    ctrl_.launchSimpleExecution();
}

void AppWindow::onSimpleExecutionDone(const std::string& executor_id, const std::string& result) {
    ctrl_.onSimpleExecutionDone(executor_id, result);
}

void AppWindow::queueTreeRefresh() {
    tree_refresh_dirty_ = true;
}

void AppWindow::queueTerminalTabsRefresh() {
    terminal_tabs_dirty_ = true;
}

void AppWindow::onPhaseChanged(team_app::Phase /*old_phase*/, team_app::Phase /*new_phase*/,
                               const std::string& /*reason*/) {
    // Currently handled inline by callers; this hook exists for future use.
}

void AppWindow::onStatusBarUpdate(int part, const std::string& text_utf8) {
    setStatusText(part, toWide(text_utf8));
}

void AppWindow::onTreeRefreshNeeded() {
    queueTreeRefresh();
}

void AppWindow::onTerminalTabsChanged() {
    queueTerminalTabsRefresh();
}

void AppWindow::onTeamPlanRefreshNeeded() {
    refreshTeamPlanFile();
}

std::string AppWindow::requestAgentSession(const std::string& id,
                                           const std::string& label_utf8,
                                           const std::string& role,
                                           const team_app::LaunchProfileRef& /*profile*/,
                                           const std::string& /*prompt*/,
                                           const std::string& cwd) {
    return ensureAgentSession(id, toWide(label_utf8), role, cwd);
}

bool AppWindow::requestPromptQueue(const std::string& process_id,
                                   const std::string& prompt,
                                   const std::string& tag,
                                   bool resume_context,
                                   bool prioritize) {
    return queueRuntimePrompt(process_id, prompt, tag, resume_context, prioritize);
}

bool AppWindow::requestProjectTrust(const std::string& cwd) {
    return ensureProjectTrust(cwd);
}

std::string AppWindow::requestAgentTranscript(const std::string& agent_id) const {
    return buildAgentTranscript(agent_id);
}

unsigned long long AppWindow::currentTickMs() const {
    return static_cast<unsigned long long>(GetTickCount64());
}

CommandResult AppWindow::runCommand(const std::vector<std::string>& command_args,
                                    const std::string& cwd,
                                    int timeout_ms) {
    return agents_.runCommand(command_args, cwd, timeout_ms);
}

bool AppWindow::confirmProjectTrust(const std::wstring& message,
                                    const std::wstring& title) {
    return MessageBoxW(hwnd_, message.c_str(), title.c_str(), MB_ICONQUESTION | MB_YESNO) == IDYES;
}

std::wstring AppWindow::toWideText(const std::string& text) const {
    return toWide(text);
}

std::string AppWindow::buildSnapshotJson() {
    return buildSnapshot();
}
