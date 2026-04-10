#import <AppKit/AppKit.h>
#import <ApplicationServices/ApplicationServices.h>

#import "MacShellLabels.h"
#import "PlaceholderRegionView.h"
#import "TeamAppWindowController.h"
#import "app_window_mac.h"
#import "terminal_view_mac.h"

#include "agent_process_mac.h"
#include "automation_controller.h"
#include "command_result.h"
#include "environment_service.h"
#include "launch_profile_utils.h"
#include "platform_utils.h"
#include "session_restore_service.h"
#include "team_shell_preview.h"
#include "team_types.h"
#include "team_workflow_controller.h"
#include "team_workflow_delegate.h"

#include <filesystem>
#include <cstdio>
#include <fstream>
#include <future>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <sstream>
#include <string>
#include <vector>

@class TeamAppWindowController;

namespace {

using json = nlohmann::json;

constexpr CGFloat kWindowWidth = 1100.0;
constexpr CGFloat kWindowHeight = 864.0;
constexpr CGFloat kMargin = 18.0;
constexpr CGFloat kToolbarHeight = 188.0;
constexpr CGFloat kSidebarWidth = 260.0;
constexpr CGFloat kSidebarArtHeight = 168.0;
constexpr CGFloat kStatusHeight = 30.0;

NSColor* WizardColor(CGFloat red, CGFloat green, CGFloat blue, CGFloat alpha = 1.0) {
    return [NSColor colorWithCalibratedRed:red / 255.0
                                     green:green / 255.0
                                      blue:blue / 255.0
                                     alpha:alpha];
}

NSColor* AppBackgroundColor() { return WizardColor(0.0, 0.0, 0.0); }
NSColor* PanelBackgroundColor() { return WizardColor(10.0, 10.0, 14.0); }
NSColor* PanelBorderColor() { return WizardColor(76.0, 76.0, 76.0); }
NSColor* EditBackgroundColor() { return WizardColor(18.0, 18.0, 18.0); }
NSColor* AccentColor() { return WizardColor(255.0, 253.0, 85.0); }
NSColor* LabelColor() { return WizardColor(255.0, 0.0, 255.0); }
NSColor* TextColor() { return WizardColor(0.0, 232.0, 232.0); }
NSColor* DimColor() { return WizardColor(150.0, 150.0, 118.0); }
NSColor* StatusBackgroundColor() { return WizardColor(8.0, 16.0, 18.0); }

void StylePanel(NSView* view, NSColor* fill, NSColor* border) {
    view.wantsLayer = YES;
    view.layer.backgroundColor = fill.CGColor;
    view.layer.borderColor = border.CGColor;
    view.layer.borderWidth = 1.0;
    view.layer.cornerRadius = 0.0;
}

NSFont* TitleFont() {
    return [NSFont fontWithName:@"Avenir Next Condensed Demi Bold" size:18.0] ?:
           [NSFont boldSystemFontOfSize:18.0];
}

NSFont* HeaderFont() {
    return [NSFont fontWithName:@"Avenir Next Demi Bold" size:13.0] ?:
           [NSFont boldSystemFontOfSize:13.0];
}

NSFont* BodyFont() { return [NSFont systemFontOfSize:12.0]; }
NSFont* MonoFont() { return [NSFont monospacedSystemFontOfSize:12.0 weight:NSFontWeightRegular]; }

NSTextField* MakeLabel(NSString* text, NSColor* color, NSFont* font) {
    NSTextField* label = [NSTextField labelWithString:text ?: @""];
    label.backgroundColor = [NSColor clearColor];
    label.textColor = color;
    label.font = font;
    label.lineBreakMode = NSLineBreakByTruncatingTail;
    return label;
}

NSButton* MakeActionButton(NSString* title) {
    NSButton* button = [[[NSButton alloc] initWithFrame:NSZeroRect] autorelease];
    button.title = title ?: @"";
    button.font = HeaderFont();
    button.bezelStyle = NSBezelStyleRegularSquare;
    return button;
}

NSTextField* MakeInputField(NSString* placeholder) {
    NSTextField* field = [[[NSTextField alloc] initWithFrame:NSZeroRect] autorelease];
    field.placeholderString = placeholder ?: @"";
    field.drawsBackground = YES;
    field.backgroundColor = EditBackgroundColor();
    field.textColor = TextColor();
    field.font = BodyFont();
    field.bordered = YES;
    return field;
}

NSScrollView* MakeTextArea(NSTextView** outTextView, BOOL editable) {
    NSScrollView* scrollView = [[[NSScrollView alloc] initWithFrame:NSZeroRect] autorelease];
    scrollView.hasVerticalScroller = YES;
    scrollView.hasHorizontalScroller = NO;
    scrollView.borderType = NSBezelBorder;
    scrollView.drawsBackground = YES;
    scrollView.backgroundColor = EditBackgroundColor();

    NSTextView* textView = [[[NSTextView alloc] initWithFrame:NSZeroRect] autorelease];
    textView.editable = editable;
    textView.selectable = YES;
    textView.drawsBackground = YES;
    textView.backgroundColor = EditBackgroundColor();
    textView.textColor = TextColor();
    textView.font = MonoFont();
    textView.insertionPointColor = AccentColor();
    textView.verticallyResizable = YES;
    textView.horizontallyResizable = NO;
    [[textView textContainer] setContainerSize:NSMakeSize(CGFLOAT_MAX, CGFLOAT_MAX)];
    [[textView textContainer] setWidthTracksTextView:YES];
    scrollView.documentView = textView;

    if (outTextView) {
        *outTextView = textView;
    }
    return scrollView;
}

NSString* ToNSString(const std::string& text) {
    return [NSString stringWithUTF8String:text.c_str()] ?: @"";
}

std::string ToStdString(NSString* text) {
    return text ? std::string([text UTF8String]) : std::string{};
}

std::string shellQuote(const std::string& text) {
    std::string quoted = "'";
    for (char ch : text) {
        if (ch == '\'') {
            quoted += "'\\''";
        } else {
            quoted.push_back(ch);
        }
    }
    quoted.push_back('\'');
    return quoted;
}

struct AutomationPermissionState {
    bool accessibility_granted = false;
    bool screen_recording_granted = true;

    bool ready() const {
        return accessibility_granted && screen_recording_granted;
    }
};

AutomationPermissionState queryAutomationPermissionState() {
    AutomationPermissionState state;
    state.accessibility_granted = AXIsProcessTrusted();
    if (@available(macOS 10.15, *)) {
        state.screen_recording_granted = CGPreflightScreenCaptureAccess();
    }
    return state;
}

std::string automationPermissionShortLabel(const AutomationPermissionState& state) {
    if (state.ready()) {
        return "ready";
    }
    if (!state.accessibility_granted && !state.screen_recording_granted) {
        return "needs Access + Screen";
    }
    if (!state.accessibility_granted) {
        return "needs Access";
    }
    return "needs Screen";
}

std::string automationPermissionGuidance(const AutomationPermissionState& state) {
    if (state.ready()) {
        return "Desktop automation permissions are ready.";
    }
    if (!state.accessibility_granted && !state.screen_recording_granted) {
        return "Desktop automation needs Accessibility and Screen Recording in System Settings > Privacy & Security.";
    }
    if (!state.accessibility_granted) {
        return "Desktop automation needs Accessibility permission in System Settings > Privacy & Security > Accessibility.";
    }
    return "Desktop automation needs Screen Recording permission in System Settings > Privacy & Security > Screen Recording.";
}

} // namespace

@interface FlippedView : NSView
@end

@implementation FlippedView
- (BOOL)isFlipped { return YES; }
@end

@interface SidebarTreeNode : NSObject {
@private
    NSString* title_;
    NSString* agentId_;
    NSArray* children_;
}
- (instancetype)initWithTitle:(NSString*)title
                      agentId:(NSString*)agentId
                     children:(NSArray*)children;
- (NSString*)title;
- (NSString*)agentId;
- (NSArray*)children;
@end

@implementation SidebarTreeNode

- (instancetype)initWithTitle:(NSString*)title
                      agentId:(NSString*)agentId
                     children:(NSArray*)children {
    self = [super init];
    if (!self) {
        return nil;
    }
    title_ = [title copy];
    agentId_ = [agentId copy];
    children_ = [children copy];
    return self;
}

- (void)dealloc {
    [title_ release];
    [agentId_ release];
    [children_ release];
    [super dealloc];
}

- (NSString*)title { return title_; }
- (NSString*)agentId { return agentId_; }
- (NSArray*)children { return children_; }

@end

@interface WizardSidebarArtView : NSView
@end

@implementation WizardSidebarArtView

- (BOOL)isFlipped { return YES; }

- (void)drawRect:(NSRect)dirtyRect {
    [super drawRect:dirtyRect];
    [PanelBackgroundColor() setFill];
    NSRectFill(dirtyRect);
    [WizardColor(0.0, 176.0, 190.0) setFill];
    NSRectFill(NSMakeRect(0.0, 0.0, NSWidth(self.bounds), 2.0));
    [WizardColor(255.0, 110.0, 220.0) setFill];
    NSRectFill(NSMakeRect(28.0, 48.0, 44.0, 34.0));
    NSRectFill(NSMakeRect(38.0, 80.0, 24.0, 18.0));
    [WizardColor(40.0, 96.0, 220.0) setFill];
    NSRectFill(NSMakeRect(132.0, 48.0, 44.0, 28.0));
    NSRectFill(NSMakeRect(142.0, 74.0, 24.0, 18.0));
    NSDictionary* attrs = @{
        NSFontAttributeName : [NSFont monospacedSystemFontOfSize:11.0 weight:NSFontWeightMedium],
        NSForegroundColorAttributeName : DimColor()
    };
    [@"ERASMUS" drawAtPoint:NSMakePoint(20.0, 18.0) withAttributes:attrs];
    [@"FENRUS" drawAtPoint:NSMakePoint(130.0, 18.0) withAttributes:attrs];
}

@end

namespace team_app::mac {

struct LaunchSettings {
    TeamRunMode run_mode = TeamRunMode::Full;
    LaunchProfile default_profile;
    std::optional<LaunchPreset> fenrus_override;
};

class ShellAdapter final : public WorkflowDelegate,
                           public EnvironmentService::Delegate,
                           public AutomationController::Delegate {
public:
    explicit ShellAdapter(TeamAppWindowController* owner)
        : owner_(owner),
          ctrl_(wf_),
          runtime_host_(runtime::createRuntimeHost()),
          restore_service_(),
          environment_service_(*this),
          automation_controller_(*this) {
        ctrl_.setDelegate(this);
        default_profile_.preset = LaunchPreset::Codex;
        default_profile_.interactive_backend = SessionBackend::ConPty;
        automation_controller_.init(automationState(),
                                    wf_,
                                    0);
        refreshRecentRestoreEntries();
        maybeAnnounceAutomationPermissions();
        refreshStatusBar();
    }

    ~ShellAdapter() override {
        persistRestoreState(true);
        automation_controller_.shutdown(automationState(), wf_);
        runtime_host_->killAll();
        runtime_host_->clearAll();
    }

    SessionPreview preview() const {
        return buildSessionPreview(
            {.wf = wf_,
             .prompt_text = prompt_text_,
             .backend_label = "mac-runtime",
             .summary_text = {},
             .selected_agent_id = selected_agent_id_,
             .selected_terminal_agent_id = selected_terminal_agent_id_,
             .transcript_for_agent =
                 [this](const std::string& agent_id) { return buildAgentTranscript(agent_id); }});
    }

    const std::string& leftStatus() const { return left_status_; }
    const std::string& middleStatus() const { return middle_status_; }
    const std::string& rightStatus() const { return right_status_; }
    const std::string& promptTextValue() const { return prompt_text_; }
    const std::string& chatInputTextValue() const { return chat_input_text_; }
    const std::string& terminalInputTextValue() const { return terminal_input_text_; }
    const std::string& selectedTerminalAgentIdValue() const { return selected_terminal_agent_id_; }
    bool terminalShowLowSignal() const { return terminal_show_low_signal_; }
    int currentTabValue() const { return current_tab_; }

    void setPromptText(const std::string& text) { prompt_text_ = text; }
    void setChatInputText(const std::string& text) { chat_input_text_ = text; }
    void setTerminalInputText(const std::string& text) { terminal_input_text_ = text; }
    void setCurrentTab(int tab) { current_tab_ = tab; }
    void setSelectedTerminalAgentId(const std::string& agent_id) {
        if (!agent_id.empty()) {
            selected_terminal_agent_id_ = agent_id;
            selected_agent_id_ = agent_id;
        }
    }
    void setTerminalShowLowSignal(bool enabled) { terminal_show_low_signal_ = enabled; }

    void tick() {
        automation_controller_.poll(automationState(), wf_);
        runtime_host_->pollOutput([](runtime::Session&, const std::string&) {});
        for (runtime::Session* session : runtime_host_->allSessions()) {
            if (!session) {
                continue;
            }
            while (auto completed = session->drainCompletedPrompt()) {
                ctrl_.handleCompletedPrompt(
                    ctrl_.resolveAgentIdForProcess(std::string(session->id())),
                    completed->tag,
                    completed->response);
            }
            if (session->hasFinishedRun() && !session->completionHandled()) {
                handleAgentTermination(std::string(session->id()));
                session->markCompletionHandled(session->hasFinishedRun());
            }
        }
        refreshStatusBar();
    }

    void startTask(const LaunchSettings& settings, const std::string& task) {
        if (trimCopy(task).empty()) {
            return;
        }
        default_profile_ = settings.default_profile;
        fenrus_launcher_override_ = settings.fenrus_override;
        prompt_text_.clear();
        current_session_chat_start_index_ = wf_.chat_lines.size();
        wf_.current_task_utf8 = task;
        wf_.run_mode = settings.run_mode;
        wf_.target_project_path = std::filesystem::current_path().string();
        wf_.session_title = deriveSessionTitle(task, wf_.target_project_path);
        wf_.phase = Phase::Planning;
        wf_.erasmus_plan.clear();
        wf_.synthesis_result.clear();
        wf_.validation_result.clear();
        wf_.worker_finished.clear();
        wf_.worker_subplan_states.clear();
        wf_.completion_review_states.clear();
        wf_.pending_agent_resumes.clear();
        wf_.last_completed_response.clear();
        wf_.chat_lines.clear();
        wf_.tree_agents.clear();
        TreeAgent erasmus{"erasmus", L"Erasmus", "leader", "planning", {}};
        if (wf_.run_mode == TeamRunMode::Full) {
            erasmus.children.push_back({"worker-1", L"Worker 1", "worker", "waiting", {}});
            erasmus.children.push_back({"worker-2", L"Worker 2", "worker", "waiting", {}});
            erasmus.children.push_back({"worker-3", L"Worker 3", "worker", "waiting", {}});
        }
        wf_.tree_agents.push_back(std::move(erasmus));
        wf_.tree_agents.push_back({"fenrus", L"Fenrus", "leader", "waiting", {}});
        selected_agent_id_ = "erasmus";
        selected_terminal_agent_id_ = "erasmus";
        left_status_ = "Planning phase";
        middle_status_ = "Team booting";
        addChatLineLocal(L"System", L"Creating team for the new task.", 0, true);

        std::optional<bool> trust_decision = automation_trust_decision_;
        const auto env = environment_service_.ensureCodexEnvironment(
            wf_,
            default_profile_,
            default_profile_,
            wf_.target_project_path,
            cliPresetLabel(default_profile_),
            headless_prompts_,
            trust_decision,
            wf_.target_project_path);
        automation_trust_decision_ = trust_decision;
        refreshStatusBar();
        if (!env.ok) {
            addChatLineLocal(L"System",
                             utf8ToWidePortable("Environment blocked: " + wf_.mcp_detail),
                             0,
                             true);
            return;
        }

        const std::string prompt =
            settings.run_mode == TeamRunMode::Simple
                ? "You are Wizard Erasmus working in Team App simple mode. Produce a concrete execution plan without worker splitting.\n\nTask:\n" +
                      task + "\n\nProject path:\n" + wf_.target_project_path
                : "You are Wizard Erasmus leading Team App. Produce a concrete plan split into exactly three non-overlapping workers: Worker 1, Worker 2, and Worker 3.\n\nTask:\n" +
                      task + "\n\nProject path:\n" + wf_.target_project_path;
        ctrl_.routePromptToAgent("erasmus", prompt, true, "erasmus-plan");
        persistRestoreState(false);
    }

    void sendChat(const std::string& text) {
        if (trimCopy(text).empty()) {
            return;
        }
        chat_input_text_.clear();
        addChatLineLocal(L"User", utf8ToWidePortable(text), 0, false);
        ctrl_.routePromptToAgent("erasmus", text, false, "chat");
    }

    void sendTerminal(const std::string& agent_id, const std::string& text) {
        if (agent_id.empty() || trimCopy(text).empty()) {
            return;
        }
        selected_agent_id_ = agent_id;
        selected_terminal_agent_id_ = agent_id;
        terminal_input_text_.clear();
        addChatLineLocal(L"User",
                         L"[To " + utf8ToWidePortable(displayNameForAgentIdUtf8(agent_id)) + L"] " +
                             utf8ToWidePortable(text),
                         0,
                         wf_.phase == Phase::Planning);
        ctrl_.routePromptToAgent(agent_id, text, false, "manual-" + agent_id);
    }

    bool restoreFromPath(const std::filesystem::path& path, bool interactive_request = true) {
        if (path.empty()) {
            return false;
        }
        auto restored = restore_service_.loadRestoreState(
            {.state_path = path,
             .fallback_session_id = "restored-" + localTimestampForFilenamePortable(),
             .current_tick_ms = monotonicTickMs(),
             .erana_enabled = false,
             .derive_session_title =
                 [this](const std::string& task, const std::string& project) {
                     return deriveSessionTitle(task, project);
                 },
             .launch_profile_from_json = [](const json& payload) {
                 return deserializeLaunchProfile(payload);
             }});
        if (!restored) {
            if (interactive_request) {
                middle_status_ = "Restore failed";
            }
            return false;
        }

        runtime_host_->clearAll();
        wf_ = restored->wf;
        default_profile_ = restored->default_profile;
        agent_overrides_ = restored->agent_overrides;
        fenrus_launcher_override_ = restored->fenrus_launcher_override;
        selected_agent_id_ = restored->selected_agent_id;
        selected_terminal_agent_id_ = restored->selected_terminal_agent_id;
        terminal_show_low_signal_ = restored->terminal_show_low_signal;
        prompt_text_ = restored->prompt_edit_text;
        chat_input_text_ = restored->chat_input_text;
        terminal_input_text_ = restored->terminal_input_text;
        current_tab_ = restored->current_tab;

        auto replay = restore_service_.replayRestoreSessions(
            {.data = *restored,
             .current_tick_ms = monotonicTickMs(),
             .restore_runtime_session =
                 [this](const json& state) {
                     auto opened = runtime_host_->restoreSession(state);
                     return opened.ok() ? std::string(opened.session->id()) : std::string{};
                 },
             .resolve_agent_id_for_session =
                 [this](std::string_view id) { return ctrl_.resolveAgentIdForProcess(std::string(id)); }});
        (void)replay;
        (void)restore_service_.repairRestoredRuntimeState(
            {.wf = wf_,
             .host = *runtime_host_,
             .resolve_agent_id_for_session =
                 [this](std::string_view id) { return ctrl_.resolveAgentIdForProcess(std::string(id)); },
             .leader_baseline_status =
                 [this](const std::string& id) { return ctrl_.leaderBaselineStatus(id); }});
        left_status_ = "Restore ready";
        middle_status_ = "Session restored";
        refreshStatusBar();
        persistRestoreState(false);
        return true;
    }

    void persistRestoreState(bool shutdown_snapshot) {
        restore_service_.persistRestorableSessionState(
            {.wf = wf_,
             .host = *runtime_host_,
             .chat_mutex = chat_mutex_,
             .agent_overrides = agent_overrides_,
             .fenrus_launcher_override = fenrus_launcher_override_,
             .fenrus_launcher_follows_shared_profile = false,
             .run_artifact_dir = run_artifact_dir_,
             .restore_state_path = restore_state_path_,
             .default_profile = default_profile_,
             .current_tab = current_tab_,
             .current_session_chat_start_index = current_session_chat_start_index_,
             .selected_agent_id = selected_agent_id_,
             .selected_terminal_agent_id = selected_terminal_agent_id_,
             .terminal_show_low_signal = terminal_show_low_signal_,
             .prompt_edit_text = prompt_text_,
             .chat_input_text = chat_input_text_,
             .terminal_input_text = terminal_input_text_,
             .current_phase_label = [this]() { return ctrl_.currentPhaseLabel(); },
             .launch_profile_to_json = [](const LaunchProfile& profile) {
                 return serializeLaunchProfile(profile);
             },
             .resolve_agent_id_for_session =
                 [this](std::string_view id) { return ctrl_.resolveAgentIdForProcess(std::string(id)); },
             .refresh_recent_restore_entries = [this]() { refreshRecentRestoreEntries(); }},
            shutdown_snapshot);
    }

    // WorkflowDelegate
    void onChatLine(ChatLineRole role,
                    const std::string& sender_utf8,
                    const std::string& text_utf8,
                    bool plan_related) override {
        std::uint32_t color = role == ChatLineRole::Error ? 0x0000FF : 0;
        addChatLineLocal(utf8ToWidePortable(sender_utf8), utf8ToWidePortable(text_utf8), color, plan_related);
    }
    void onRunLogEvent(const std::string&, const std::string& detail) override {
        if (!detail.empty()) {
            middle_status_ = tailExcerpt(detail, 80);
        }
    }
    void onAgentStatusChanged(const std::string& agent_id, const std::string& new_status) override {
        if (TreeAgent* agent = findTreeAgentMutable(wf_.tree_agents, agent_id)) {
            agent->status = new_status;
        }
    }
    void onPhaseChanged(Phase, Phase new_phase, const std::string&) override {
        switch (new_phase) {
        case Phase::Planning: left_status_ = "Planning phase"; break;
        case Phase::Execution: left_status_ = "Execution phase"; break;
        case Phase::Synthesis: left_status_ = "Synthesis phase"; break;
        case Phase::Validation: left_status_ = "Validation phase"; break;
        case Phase::Complete: left_status_ = "Complete"; break;
        case Phase::Idle: default: left_status_ = "Ready"; break;
        }
    }
    void onStatusBarUpdate(int part, const std::string& text_utf8) override {
        if (part == 0) left_status_ = text_utf8;
        else if (part == 1) middle_status_ = text_utf8;
        else right_status_ = text_utf8;
    }
    void onTreeRefreshNeeded() override {}
    void onTerminalTabsChanged() override {}
    void onTeamPlanRefreshNeeded() override { persistRestoreState(false); }
    std::string requestAgentSession(const std::string& id,
                                    const std::string& label_utf8,
                                    const std::string& role,
                                    const LaunchProfileRef& profile,
                                    const std::string& prompt,
                                    const std::string& cwd) override {
        return ensureAgentSession(id, utf8ToWidePortable(label_utf8), role, fromRef(profile), prompt, cwd);
    }
    bool requestPromptQueue(const std::string& process_id,
                            const std::string& prompt,
                            const std::string& tag,
                            bool resume_context,
                            bool prioritize) override {
        if (runtime::Session* session = runtime_host_->findSession(process_id)) {
            return session->queuePrompt({prompt, tag, resume_context, prioritize}).ok();
        }
        return false;
    }
    bool requestProjectTrust(const std::string& cwd) override {
        std::optional<bool> trust_decision;
        const auto result = environment_service_.ensureProjectTrust(
            wf_,
            cwd,
            cliPresetLabel(default_profile_),
            headless_prompts_,
            trust_decision,
            cwd);
        refreshStatusBar();
        return result.ok;
    }
    std::string requestAgentTranscript(const std::string& agent_id) const override {
        return buildAgentTranscript(agent_id);
    }
    unsigned long long currentTickMs() const override { return monotonicTickMs(); }
    bool dispatchPromptToRuntime(const std::string& agent_id,
                                 const std::string& prompt,
                                 const std::string& tag,
                                 const std::string& role,
                                 const std::string& cwd,
                                 bool fresh_context,
                                 bool prioritize) override {
        const TreeAgent* agent = findTreeAgent(wf_.tree_agents, agent_id);
        const std::wstring label = agent ? agent->label : utf8ToWidePortable(displayNameForAgentIdUtf8(agent_id));
        const LaunchProfile profile = profileForAgent(agent_id);
        const std::string process_id =
            ensureAgentSession(agent_id, label, role, profile, std::string{}, cwd);
        if (process_id.empty()) {
            return false;
        }
        if (runtime::Session* session = runtime_host_->findSession(process_id)) {
            return session->queuePrompt({prompt, tag, !fresh_context, prioritize}).ok();
        }
        return false;
    }
    void onTerminalAgentRouted(const std::string& agent_id) override {
        selected_terminal_agent_id_ = agent_id;
        selected_agent_id_ = agent_id;
    }
    void requestEranaCommentary(const std::string&, const std::string&, const std::string&, const std::string&) override {}
    void onValidationDone(const std::string& response) override {
        wf_.validation_result = response;
        ctrl_.setPhase(Phase::Complete, "validation_done");
    }
    void dispatchInitialErasmusPlanIfReady(bool) override {}
    void startCompletedSessionFollowUpTask(const std::string& detail) override {
        if (!trimCopy(detail).empty()) {
            wf_.deferred_follow_up_notes.push_back(detail);
        }
    }
    int applySupervisorDirectivesFromResponse(const std::string& supervisor_id,
                                              const std::string& response,
                                              std::vector<std::string>* targets) override {
        return ctrl_.applySupervisorDirectives(supervisor_id, response, targets);
    }
    bool applyPeerLeaderNote(const std::string& leader_id, const std::string& response) override {
        std::optional<std::string> note = parsePeerLeaderNote(response);
        if (!note || trimCopy(*note).empty()) {
            return false;
        }
        const std::string peer_id = peerLeaderId(leader_id);
        if (peer_id.empty()) {
            return false;
        }
        ctrl_.routePromptToAgent(peer_id,
                                 "Peer supervision note from " + promptIdentityForAgent(leader_id) +
                                     ":\n\n" + *note,
                                 false,
                                 "leader-note-" + leader_id);
        return true;
    }
    void restoreAgentVisibleStatus(const std::string& agent_id) override {
        if (TreeAgent* agent = findTreeAgentMutable(wf_.tree_agents, agent_id)) {
            agent->status = agentDerivedVisibleStatus(agent_id);
        }
    }
    bool agentHasActiveOrPendingTurn(const std::string& agent_id) const override {
        if (wf_.pending_agent_resumes.contains(agent_id)) {
            return true;
        }
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            return session->awaitingResponse() || session->hasLiveProcess();
        }
        return false;
    }
    bool agentHasTagActiveOrQueued(const std::string& agent_id, const std::string& tag) const override {
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            const auto snap = session->snapshot();
            if (snap.current_run_turn && snap.current_run_turn->tag == tag) {
                return true;
            }
            for (const auto& queued : snap.queued_turns) {
                if (queued.tag == tag) {
                    return true;
                }
            }
        }
        return false;
    }
    void onStateAuditIssue(const std::string& title, const std::string& detail) override {
        middle_status_ = tailExcerpt(title + " " + detail, 120);
    }
    std::vector<std::string> activeExecAgentIds() const override {
        std::vector<std::string> ids;
        for (runtime::Session* session : runtime_host_->allSessions()) {
            if (session && session->usesExecTransport()) {
                ids.push_back(ctrl_.resolveAgentIdForProcess(std::string(session->id())));
            }
        }
        return ids;
    }
    bool legacyProcessNeedsRecovery(const std::string& proc_id, const std::string& agent_id) const override {
        runtime::Session* session = runtime_host_->findSession(proc_id);
        return session && session->transport() == runtime::SessionTransport::LegacyPipe &&
               ctrl_.resolveAgentIdForProcess(proc_id) == agent_id && !session->hasLiveProcess();
    }
    AgentProcessSnapshot agentProcessSnapshot(const std::string& agent_id) const override {
        AgentProcessSnapshot snapshot;
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            snapshot.exists = true;
            snapshot.uses_exec_transport = session->usesExecTransport();
            snapshot.awaiting_response = session->awaitingResponse();
            snapshot.waiting_for_server_reply = session->serverTurnStarted() && session->awaitingResponse();
            snapshot.has_finished_run = session->hasFinishedRun();
            snapshot.completion_handled = session->completionHandled();
            snapshot.backend_is_legacy_pipe = session->transport() == runtime::SessionTransport::LegacyPipe;
            snapshot.is_done = session->isDone();
            snapshot.server_wait_ms = session->serverWaitDurationMs();
            snapshot.idle_ms = session->idleDurationMs();
            snapshot.run_ms = session->runDurationMs();
            snapshot.active_task_tag = session->activeTaskTag();
            snapshot.meaningful_output_size = session->snapshot().output_buffer.size();
        }
        return snapshot;
    }
    AgentFailedRunSnapshot agentFailedRunSnapshot(const std::string& agent_id) const override {
        AgentFailedRunSnapshot snapshot;
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            if (auto failed = session->failureState()) {
                snapshot.present = true;
                snapshot.prompt = failed->prompt;
                snapshot.tag = failed->tag;
                snapshot.detail = failed->detail;
                snapshot.likely_transient = failed->likely_transient;
            }
        }
        return snapshot;
    }
    void clearAgentFailedRun(const std::string& agent_id) override {
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            session->clearFailureState();
        }
    }
    bool abortStalledAgent(const std::string& agent_id, const std::string& reason) override {
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            return session->abortStalledRun(reason).ok();
        }
        return false;
    }
    void markAgentTerminationHandled(const std::string& agent_id) override {
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            session->markCompletionHandled(session->hasFinishedRun());
        }
    }
    std::string agentDerivedVisibleStatus(const std::string& agent_id) const override {
        if (wf_.pending_agent_resumes.contains(agent_id)) {
            return "paused";
        }
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            if (session->awaitingResponse()) {
                return "working";
            }
            if (session->failureState()) {
                return "paused";
            }
        }
        if (isLeaderId(agent_id)) {
            return ctrl_.leaderBaselineStatus(agent_id);
        }
        if (wf_.worker_finished.contains(agent_id) && wf_.worker_finished.at(agent_id)) {
            return "done";
        }
        return "waiting";
    }
    std::string agentVisibleStatusReason(const std::string& agent_id) const override {
        if (wf_.pending_agent_resumes.contains(agent_id)) {
            return "pending resume";
        }
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            if (session->awaitingResponse()) {
                return "active runtime turn";
            }
            if (session->failureState()) {
                return "last runtime turn failed";
            }
        }
        return "idle";
    }
    void refreshRecentRestoreEntries() override {
        restore_service_.refreshRecentRestoreEntries(
            {.wf = wf_,
             .recent_restore_fallback_scanned = recent_restore_fallback_scanned_,
             .derive_session_title =
                 [this](const std::string& task, const std::string& project) {
                     return deriveSessionTitle(task, project);
                 }});
    }
    void requestResumePendingAgentPrompts(const std::string&, bool force_resume) override {
        std::vector<std::string> ids;
        for (const auto& [agent_id, pending] : wf_.pending_agent_resumes) {
            if (!pending.wait_for_network || force_resume || wf_.network_available) {
                ids.push_back(agent_id);
            }
        }
        for (const auto& agent_id : ids) {
            PendingResume pending = wf_.pending_agent_resumes[agent_id];
            wf_.pending_agent_resumes.erase(agent_id);
            ctrl_.routePromptToAgent(agent_id, pending.prompt, true, pending.tag.empty() ? "resume" : pending.tag);
        }
    }
    bool agentNeedsRecoveryAttention(const std::string& agent_id) const override {
        return wf_.pending_agent_resumes.contains(agent_id);
    }
    std::string buildOversightPromptFor(const std::string& supervisor_id) const override {
        std::ostringstream prompt;
        prompt << "Supervisor: " << supervisor_id << "\n";
        prompt << "Phase: " << ctrl_.currentPhaseLabel() << "\n";
        prompt << "Task:\n" << wf_.current_task_utf8 << "\n\n";
        for (const auto& worker_id : ctrl_.superviseeIds(supervisor_id)) {
            prompt << worker_id << " transcript:\n" << tailExcerpt(buildAgentTranscript(worker_id), 1200) << "\n\n";
        }
        return prompt.str();
    }
    std::size_t agentTranscriptSize(const std::string& agent_id) const override {
        return buildAgentTranscript(agent_id).size();
    }
    bool interruptActiveAgentRun(const std::string& agent_id, const std::string& reason) override {
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            return session->interruptActiveRun(reason, false).ok();
        }
        return false;
    }
    double agentCpuUsagePercent(const std::string& agent_id) const override {
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            return session->sampleCpuUsagePercent();
        }
        return 0.0;
    }
    std::string agentCurrentModel(const std::string& agent_id) const override {
        return profileForAgent(agent_id).model;
    }
    void setAgentModelOverride(const std::string& agent_id, const std::string& model) override {
        LaunchProfile profile = profileForAgent(agent_id);
        profile.use_default = false;
        profile.model = model;
        agent_overrides_[agent_id] = profile;
    }

    // EnvironmentService::Delegate
    CommandResult runCommand(const std::vector<std::string>& command_args,
                             const std::string& cwd,
                             int timeout_ms) override {
        (void)timeout_ms;
        CommandResult result;
        if (command_args.empty()) {
            return result;
        }
        std::ostringstream shell;
        if (!cwd.empty()) {
            shell << "cd " << shellQuote(cwd) << " && ";
        }
        for (std::size_t i = 0; i < command_args.size(); ++i) {
            if (i) {
                shell << ' ';
            }
            shell << shellQuote(command_args[i]);
        }
        shell << " 2>&1";
        result.command_preview = shell.str();
        FILE* pipe = ::popen(shell.str().c_str(), "r");
        if (!pipe) {
            result.stderr_output = "popen failed";
            return result;
        }
        char buffer[1024];
        std::string output;
        while (std::fgets(buffer, sizeof(buffer), pipe)) {
            output += buffer;
        }
        const int status = ::pclose(pipe);
        result.exit_code = status;
        result.success = status == 0;
        result.output = output;
        result.stdout_output = output;
        return result;
    }
    bool confirmProjectTrust(const std::wstring& message, const std::wstring& title) override;
    std::wstring toWideText(const std::string& text) const override { return utf8ToWidePortable(text); }

    // AutomationController::Delegate
    std::string buildSnapshotJson() override {
        return restore_service_.buildSnapshot(
            {.wf = wf_,
             .host = *runtime_host_,
             .hwnd_value = 0,
             .current_tab = current_tab_,
             .phase_label = ctrl_.currentPhaseLabel(),
             .prompt_text = prompt_text_,
             .window_title = wf_.session_title,
             .team_plan_path = {},
             .selected_agent_id = selected_agent_id_,
             .selected_terminal_id = selected_terminal_agent_id_,
             .terminal_tab_count = 0,
             .terminal_show_low_signal = terminal_show_low_signal_,
             .automation_prefix = automation_prefix_,
             .artifact_dir = artifact_dir_,
             .automation_cmd_path = automation_cmd_path_,
             .automation_resp_path = automation_resp_path_,
             .run_artifact_dir = run_artifact_dir_,
             .run_log_path = run_log_path_,
             .restore_state_path = restore_state_path_,
             .default_profile = default_profile_,
             .fenrus_launcher_override = fenrus_launcher_override_,
             .fenrus_launcher_follows_shared_profile = false,
             .codex_cli_available = codexCliAvailablePortable(),
             .codex_cli_path = resolveCodexCliPathPortable(),
             .open_incident_count = ctrl_.countOpenStateAuditIssues(),
             .sidebar_art_enabled = true,
             .sidebar_art_frame = 0,
             .profile_for_agent = [this](const std::string& agent_id) { return profileForAgent(agent_id); },
             .provider_for_agent = [](const std::string&, const LaunchProfile& profile) {
                 return launchPresetNamePortable(profile.preset);
             },
             .status_reason_for_agent = [this](const std::string& agent_id) {
                 return agentVisibleStatusReason(agent_id);
             },
             .approval_state_for_agent = [this](const std::string& agent_id) {
                 return ctrl_.buildApprovalState(agent_id);
             },
             .launch_profile_to_json = [](const LaunchProfile& profile) {
                 return serializeLaunchProfile(profile);
             }});
    }
    std::string currentPhaseLabel() const override { return ctrl_.currentPhaseLabel(); }
    json buildChatSnapshot() const override {
        json lines = json::array();
        for (const auto& line : wf_.chat_lines) {
            lines.push_back(
                json{{"sender", wideToUtf8Portable(line.sender)},
                     {"text", wideToUtf8Portable(line.text)},
                     {"plan_related", line.plan_related}});
        }
        return lines;
    }
    std::string summaryTextUtf8() const override { return preview().summary; }
    json buildTerminalSnapshots() const override {
        json terminals = json::object();
        std::vector<const TreeAgent*> flat;
        flattenTreeAgents(wf_.tree_agents, flat);
        for (const TreeAgent* agent : flat) {
            if (!agent) {
                continue;
            }
            terminals[agent->id] = buildAgentTranscript(agent->id);
        }
        return terminals;
    }
    void queueTeamCreation(const std::string& task) override {
        startTask({.run_mode = TeamRunMode::Full, .default_profile = default_profile_}, task);
    }
    void selectAgentForAutomation(const std::string& agent_id, bool) override {
        selected_agent_id_ = agent_id;
        selected_terminal_agent_id_ = agent_id;
    }
    void sendTerminalForAutomation(const std::string& agent_id, const std::string& text) override {
        sendTerminal(agent_id, text);
    }
    bool setControlTextForAutomation(const std::string& control,
                                     const std::wstring& text,
                                     std::string& error) override {
        if (control == "prompt") {
            prompt_text_ = wideToUtf8Portable(text);
            return true;
        }
        if (control == "chat_input") {
            chat_input_text_ = wideToUtf8Portable(text);
            return true;
        }
        if (control == "terminal_input") {
            terminal_input_text_ = wideToUtf8Portable(text);
            return true;
        }
        error = "unsupported control";
        return false;
    }
    bool clickControlForAutomation(const std::string& control, std::string& error) override {
        if (control == "go_button") {
            startTask({.run_mode = wf_.run_mode, .default_profile = default_profile_}, prompt_text_);
            return true;
        }
        error = "unsupported control";
        return false;
    }
    bool sendKeyForAutomation(const std::string&, const std::string&, bool, bool, bool, std::string& error) override {
        error = automationPermissionGuidance(queryAutomationPermissionState());
        return false;
    }
    bool selectComboForAutomation(const std::string&, int, std::string& error) override {
        error = "unsupported";
        return false;
    }
    bool setCheckForAutomation(const std::string& control, bool checked, std::string& error) override {
        if (control == "terminal_trace") {
            terminal_show_low_signal_ = checked;
            return true;
        }
        error = "unsupported";
        return false;
    }
    bool selectTabForAutomation(const std::string&, int index, std::string& error) override {
        current_tab_ = index;
        if (index < 0) {
            error = "invalid tab";
            return false;
        }
        return true;
    }
    bool invokeAutomationAction(const std::string&, std::string& error) override {
        error = automationPermissionGuidance(queryAutomationPermissionState());
        return false;
    }
    std::string controlTextForAutomation(const std::string& control, std::string& error) override {
        if (control == "terminal_view") {
            return buildAgentTranscript(selected_terminal_agent_id_);
        }
        error = "unsupported";
        return {};
    }
    std::string selectedAgentId() const override { return selected_agent_id_; }
    std::string selectedTerminalAgentId() const override { return selected_terminal_agent_id_; }
    bool ensureProjectTrust(const std::string& cwd) override { return requestProjectTrust(cwd); }
    bool restoreSessionFromPath(const std::filesystem::path& path, bool interactive_request) override {
        return restoreFromPath(path, interactive_request);
    }

private:
    AutomationController::State automationState() {
        return {automation_prefix_,
                automation_cmd_path_,
                automation_resp_path_,
                automation_events_path_,
                run_log_path_,
                artifact_dir_,
                run_artifact_dir_,
                restore_state_path_,
                auto_last_seq_,
                keep_automation_artifacts_,
                headless_prompts_,
                automation_trust_decision_};
    }

    void addChatLineLocal(const std::wstring& sender,
                          const std::wstring& text,
                          std::uint32_t color,
                          bool plan_related) {
        std::lock_guard lock(chat_mutex_);
        wf_.chat_lines.push_back(ChatLine{sender, text, color, plan_related});
    }

    void refreshStatusBar() {
        const AutomationPermissionState permissions = queryAutomationPermissionState();
        middle_status_ = std::to_string(countTreeAgents(wf_.tree_agents)) + " agents";
        right_status_ = "MCP: " + wf_.mcp_status + "  Trust: " + wf_.trust_status +
                        "  Auto: " + automationPermissionShortLabel(permissions);
    }

    void maybeAnnounceAutomationPermissions() {
        const AutomationPermissionState permissions = queryAutomationPermissionState();
        if (permissions.ready() || automation_permission_guidance_announced_) {
            return;
        }
        addChatLineLocal(L"System",
                         utf8ToWidePortable(automationPermissionGuidance(permissions)),
                         0,
                         false);
        automation_permission_guidance_announced_ = true;
    }

    std::string deriveSessionTitle(const std::string& task, const std::string&) const {
        const std::string normalized = normalizeWhitespace(task);
        return normalized.empty() ? std::string("Wizard Team App")
                                  : tailExcerpt(normalized, 80);
    }

    std::string cliPresetLabel(const LaunchProfile& profile) const {
        switch (profile.preset) {
        case LaunchPreset::ClaudeCode: return "Claude Code";
        case LaunchPreset::Codex: return "Codex";
        case LaunchPreset::ClaudeLegacy: return "Claude";
        case LaunchPreset::CustomLegacy: return "Custom";
        case LaunchPreset::Gemini: return "Gemini";
        }
        return "Codex";
    }

    LaunchProfile fromRef(const LaunchProfileRef& ref) const {
        LaunchProfile profile = default_profile_;
        profile.preset = launchPresetFromNamePortable(ref.preset_name);
        profile.command = ref.command;
        profile.args = ref.args;
        profile.model = ref.model;
        profile.cwd = ref.cwd;
        profile.dangerous_mode = ref.dangerous_mode;
        profile.use_default = ref.use_default;
        profile.follow_default_launcher = ref.follow_default_launcher;
        if (profile.preset == LaunchPreset::ClaudeCode) {
            profile.interactive_backend = SessionBackend::StreamJson;
        }
        return profile;
    }

    LaunchProfile profileForAgent(const std::string& agent_id) const {
        if (auto it = agent_overrides_.find(agent_id); it != agent_overrides_.end()) {
            return it->second;
        }
        if (agent_id == "fenrus" && fenrus_launcher_override_) {
            LaunchProfile profile = default_profile_;
            profile.use_default = false;
            profile.preset = *fenrus_launcher_override_;
            if (profile.preset == LaunchPreset::ClaudeCode) {
                profile.interactive_backend = SessionBackend::StreamJson;
            } else if (profile.preset == LaunchPreset::Codex) {
                profile.interactive_backend = SessionBackend::ConPty;
            }
            return profile;
        }
        return default_profile_;
    }

    std::string ensureAgentSession(const std::string& id,
                                   const std::wstring& label,
                                   const std::string& role,
                                   const LaunchProfile& profile,
                                   const std::string& prompt,
                                   const std::string& cwd) {
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(id)) {
            return std::string(session->id());
        }
        runtime::SessionCreateRequest request;
        request.id = id;
        request.role = role;
        request.label = label;
        request.launch_profile = runtime::LaunchProfile{
            .preset = profile.preset,
            .use_default = profile.use_default,
            .follow_default_launcher = profile.follow_default_launcher,
            .command = profile.command,
            .args = profile.args,
            .model = profile.model,
            .cwd = profile.cwd,
            .dangerous_mode = profile.dangerous_mode,
            .interactive_backend = profile.interactive_backend,
        };
        request.initial_prompt = prompt;
        request.working_directory = cwd;
        auto opened = runtime_host_->createSession(request);
        return opened.ok() ? std::string(opened.session->id()) : std::string{};
    }

    std::string buildAgentTranscript(const std::string& agent_id) const {
        if (agent_id.empty()) {
            return {};
        }
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            return session->snapshot().output_buffer;
        }
        return {};
    }

    void handleAgentTermination(const std::string& process_id) {
        runtime::Session* session = runtime_host_->findSession(process_id);
        if (!session) {
            return;
        }
        const std::string base_id = ctrl_.resolveAgentIdForProcess(process_id);
        if (auto failed = session->failureState()) {
            wf_.pending_agent_resumes[base_id] = PendingResume{
                .prompt = failed->prompt,
                .tag = failed->tag,
                .detail = failed->detail,
                .wait_for_network = false,
                .automatic_retry = failed->likely_transient,
                .queued_tick = monotonicTickMs(),
            };
            if (TreeAgent* agent = findTreeAgentMutable(wf_.tree_agents, base_id)) {
                agent->status = "paused";
            }
            addChatLineLocal(L"System",
                             utf8ToWidePortable(displayNameForAgentIdUtf8(base_id) + " paused after a failed run."),
                             0,
                             false);
        }
        (void)session->finalizeFinishedRun();
    }

    TeamAppWindowController* owner_ = nil;
    TeamWorkflowState wf_;
    TeamWorkflowController ctrl_;
    std::unique_ptr<runtime::Host> runtime_host_;
    SessionRestoreService restore_service_;
    EnvironmentService environment_service_;
    AutomationController automation_controller_;
    LaunchProfile default_profile_;
    std::map<std::string, LaunchProfile> agent_overrides_;
    std::optional<LaunchPreset> fenrus_launcher_override_;
    mutable std::mutex chat_mutex_;
    std::string prompt_text_;
    std::string chat_input_text_;
    std::string terminal_input_text_;
    std::string selected_agent_id_;
    std::string selected_terminal_agent_id_;
    std::string left_status_ = "Ready";
    std::string middle_status_ = "0 agents";
    std::string right_status_ = "MCP: not_checked  Trust: not_checked";
    std::filesystem::path automation_cmd_path_;
    std::filesystem::path automation_resp_path_;
    std::filesystem::path automation_events_path_;
    std::filesystem::path run_log_path_;
    std::filesystem::path artifact_dir_;
    std::filesystem::path run_artifact_dir_;
    std::filesystem::path restore_state_path_;
    std::string automation_prefix_ = "wizard_team_app_mac";
    long long auto_last_seq_ = 0;
    bool keep_automation_artifacts_ = false;
    bool headless_prompts_ = false;
    std::optional<bool> automation_trust_decision_;
    bool terminal_show_low_signal_ = false;
    int current_tab_ = 0;
    std::size_t current_session_chat_start_index_ = 0;
    bool recent_restore_fallback_scanned_ = false;
    bool automation_permission_guidance_announced_ = false;
};

} // namespace team_app::mac

@interface TeamAppWindowController () <NSWindowDelegate, NSOutlineViewDataSource, NSOutlineViewDelegate> {
@private
    team_app::mac::SessionPreview preview_;
    std::unique_ptr<team_app::mac::ShellAdapter> shell_;
    NSArray* treeItems_;
    NSArray* terminalAgentIds_;
    NSTimer* pollTimer_;

    FlippedView* rootView_;
    FlippedView* toolbarPanel_;
    FlippedView* sidebarPanel_;
    FlippedView* statusStrip_;

    NSTextField* sessionTitleLabel_;
    NSScrollView* promptScrollView_;
    NSTextView* promptTextView_;
    NSPopUpButton* teamModePopup_;
    NSPopUpButton* launcherPopup_;
    NSPopUpButton* fenrusPopup_;
    NSButton* dangerousModeButton_;
    NSTextField* commandField_;
    NSButton* restoreButton_;
    NSButton* goButton_;

    NSScrollView* sidebarScrollView_;
    NSOutlineView* sidebarTreeView_;
    WizardSidebarArtView* sidebarArtView_;

    NSTabView* mainTabs_;
    NSScrollView* chatTranscriptScrollView_;
    NSTextView* chatTranscriptView_;
    NSTextField* chatInputField_;
    NSButton* chatSendButton_;

    FlippedView* terminalViewContainer_;
    NSSegmentedControl* terminalTabs_;
    NSTextField* terminalMetaLabel_;
    NSPopUpButton* terminalModePopup_;
    NSButton* terminalTraceButton_;
    WizardTeamTerminalView* terminalView_;
    NSTextField* terminalInputField_;
    NSButton* terminalSendButton_;

    PlaceholderRegionView* summaryRegion_;
    NSScrollView* summaryScrollView_;
    NSTextView* summaryTextView_;

    NSTextField* leftStatusLabel_;
    NSTextField* middleStatusLabel_;
    NSTextField* rightStatusLabel_;
}
- (void)buildInterface;
- (void)layoutShell;
- (void)refreshFromShell;
- (void)syncInputsToShell;
- (nullable NSString*)agentIdForSelectedTerminalSegment;
- (BOOL)confirmProjectTrustMessage:(NSString*)message title:(NSString*)title;
- (void)tickShell:(id)sender;
@end

namespace {

SidebarTreeNode* BuildSidebarNode(const team_app::AgentPreview& preview) {
    NSMutableArray* children = [NSMutableArray arrayWithCapacity:preview.children.size()];
    for (const auto& child : preview.children) {
        [children addObject:BuildSidebarNode(child)];
    }
    NSString* title = ToNSString(preview.title + "  [" + preview.status + "]");
    return [[[SidebarTreeNode alloc] initWithTitle:title
                                           agentId:ToNSString(preview.id)
                                          children:children] autorelease];
}

NSArray* BuildSidebarTree(const std::vector<team_app::AgentPreview>& previews) {
    NSMutableArray* items = [NSMutableArray arrayWithCapacity:previews.size()];
    for (const auto& preview : previews) {
        [items addObject:BuildSidebarNode(preview)];
    }
    return [[NSArray alloc] initWithArray:items];
}

void CollectTerminalTabLabels(const std::vector<team_app::AgentPreview>& previews,
                              NSMutableArray<NSString*>* labels,
                              NSMutableArray<NSString*>* ids) {
    for (const auto& preview : previews) {
        if ([labels count] >= 6) {
            return;
        }
        [labels addObject:ToNSString(preview.title)];
        [ids addObject:ToNSString(preview.id)];
        CollectTerminalTabLabels(preview.children, labels, ids);
    }
}

LaunchPreset LaunchPresetFromPopupTitle(NSString* title) {
    const std::string text = ToStdString(title);
    if (text == "Claude Code") return LaunchPreset::ClaudeCode;
    if (text == "Codex") return LaunchPreset::Codex;
    if (text == "Claude (legacy)") return LaunchPreset::ClaudeLegacy;
    if (text == "Custom (legacy)") return LaunchPreset::CustomLegacy;
    if (text == "Gemini") return LaunchPreset::Gemini;
    return LaunchPreset::Codex;
}

LaunchProfile LaunchProfileFromUi(NSString* launcherTitle,
                                  NSString* commandOverride,
                                  BOOL dangerousMode) {
    LaunchProfile profile;
    profile.preset = LaunchPresetFromPopupTitle(launcherTitle);
    profile.command = ToStdString(commandOverride);
    profile.dangerous_mode = dangerousMode;
    profile.interactive_backend =
        profile.preset == LaunchPreset::ClaudeCode ? SessionBackend::StreamJson
                                                   : (profile.preset == LaunchPreset::Codex
                                                          ? SessionBackend::ConPty
                                                          : SessionBackend::LegacyPipe);
    return profile;
}

} // namespace

@implementation TeamAppWindowController

- (instancetype)init {
    NSWindow* window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0.0, 0.0, kWindowWidth, kWindowHeight)
                                                   styleMask:(NSWindowStyleMaskTitled |
                                                              NSWindowStyleMaskClosable |
                                                              NSWindowStyleMaskMiniaturizable |
                                                              NSWindowStyleMaskResizable)
                                                     backing:NSBackingStoreBuffered
                                                       defer:NO];
    self = [super initWithWindow:window];
    [window release];
    if (!self) {
        return nil;
    }

    shell_ = std::make_unique<team_app::mac::ShellAdapter>(self);
    preview_ = shell_->preview();
    treeItems_ = BuildSidebarTree(preview_.agents);
    terminalAgentIds_ = [[NSArray alloc] init];

    [[self window] setTitle:[MacShellLabels defaultWindowTitle]];
    [[self window] setMinSize:NSMakeSize(980.0, 760.0)];
    [[self window] center];
    [[self window] setDelegate:self];

    [self buildInterface];
    [self refreshFromShell];

    pollTimer_ = [[NSTimer scheduledTimerWithTimeInterval:0.25
                                                   target:self
                                                 selector:@selector(tickShell:)
                                                 userInfo:nil
                                                  repeats:YES] retain];
    return self;
}

- (void)dealloc {
    [pollTimer_ invalidate];
    [pollTimer_ release];
    [treeItems_ release];
    [terminalAgentIds_ release];
    shell_.reset();
    [super dealloc];
}

- (void)buildInterface {
    rootView_ = [[[FlippedView alloc] initWithFrame:NSMakeRect(0.0, 0.0, kWindowWidth, kWindowHeight)] autorelease];
    StylePanel(rootView_, AppBackgroundColor(), AppBackgroundColor());
    [[self window] setContentView:rootView_];

    toolbarPanel_ = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
    StylePanel(toolbarPanel_, PanelBackgroundColor(), PanelBorderColor());
    [rootView_ addSubview:toolbarPanel_];

    sessionTitleLabel_ = MakeLabel([MacShellLabels defaultSessionTitle], AccentColor(), TitleFont());
    [toolbarPanel_ addSubview:sessionTitleLabel_];

    promptScrollView_ = MakeTextArea(&promptTextView_, YES);
    [toolbarPanel_ addSubview:promptScrollView_];

    teamModePopup_ = [[[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO] autorelease];
    [teamModePopup_ addItemsWithTitles:[MacShellLabels teamModeOptions]];
    [teamModePopup_ selectItemWithTitle:@"Full"];
    [toolbarPanel_ addSubview:teamModePopup_];

    launcherPopup_ = [[[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO] autorelease];
    [launcherPopup_ addItemsWithTitles:[MacShellLabels launcherOptions]];
    [launcherPopup_ selectItemWithTitle:@"Codex"];
    [toolbarPanel_ addSubview:launcherPopup_];

    fenrusPopup_ = [[[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO] autorelease];
    [fenrusPopup_ addItemsWithTitles:[MacShellLabels fenrusLauncherOptions]];
    [toolbarPanel_ addSubview:fenrusPopup_];

    dangerousModeButton_ = [[[NSButton alloc] initWithFrame:NSZeroRect] autorelease];
    dangerousModeButton_.buttonType = NSButtonTypeSwitch;
    dangerousModeButton_.title = [MacShellLabels dangerousModeLabel];
    dangerousModeButton_.state = NSControlStateValueOn;
    [toolbarPanel_ addSubview:dangerousModeButton_];

    commandField_ = MakeInputField([MacShellLabels commandOverridePlaceholder]);
    [toolbarPanel_ addSubview:commandField_];

    restoreButton_ = MakeActionButton([MacShellLabels restoreButtonLabel]);
    restoreButton_.target = self;
    restoreButton_.action = @selector(handleRestore:);
    [toolbarPanel_ addSubview:restoreButton_];

    goButton_ = MakeActionButton([MacShellLabels goButtonLabel]);
    goButton_.target = self;
    goButton_.action = @selector(handleGo:);
    [toolbarPanel_ addSubview:goButton_];

    sidebarPanel_ = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
    StylePanel(sidebarPanel_, PanelBackgroundColor(), PanelBorderColor());
    [rootView_ addSubview:sidebarPanel_];

    sidebarTreeView_ = [[[NSOutlineView alloc] initWithFrame:NSZeroRect] autorelease];
    NSTableColumn* column = [[[NSTableColumn alloc] initWithIdentifier:@"agents"] autorelease];
    [column setWidth:220.0];
    [sidebarTreeView_ addTableColumn:column];
    [sidebarTreeView_ setOutlineTableColumn:column];
    [sidebarTreeView_ setHeaderView:nil];
    [sidebarTreeView_ setDelegate:self];
    [sidebarTreeView_ setDataSource:self];
    [sidebarTreeView_ setBackgroundColor:EditBackgroundColor()];
    if ([sidebarTreeView_ respondsToSelector:@selector(setStyle:)]) {
        [sidebarTreeView_ setStyle:NSTableViewStyleSourceList];
    }

    sidebarScrollView_ = [[[NSScrollView alloc] initWithFrame:NSZeroRect] autorelease];
    sidebarScrollView_.hasVerticalScroller = YES;
    sidebarScrollView_.borderType = NSBezelBorder;
    sidebarScrollView_.drawsBackground = YES;
    sidebarScrollView_.backgroundColor = EditBackgroundColor();
    sidebarScrollView_.documentView = sidebarTreeView_;
    [sidebarPanel_ addSubview:sidebarScrollView_];

    sidebarArtView_ = [[[WizardSidebarArtView alloc] initWithFrame:NSZeroRect] autorelease];
    StylePanel(sidebarArtView_, PanelBackgroundColor(), PanelBorderColor());
    [sidebarPanel_ addSubview:sidebarArtView_];

    mainTabs_ = [[[NSTabView alloc] initWithFrame:NSZeroRect] autorelease];
    [rootView_ addSubview:mainTabs_];

    FlippedView* chatView = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
    chatTranscriptScrollView_ = MakeTextArea(&chatTranscriptView_, NO);
    [chatView addSubview:chatTranscriptScrollView_];
    chatInputField_ = MakeInputField(@"Type a message to the team.");
    [chatView addSubview:chatInputField_];
    chatSendButton_ = MakeActionButton([MacShellLabels chatSendLabel]);
    chatSendButton_.target = self;
    chatSendButton_.action = @selector(handleChatSend:);
    [chatView addSubview:chatSendButton_];
    NSTabViewItem* chatTab = [[[NSTabViewItem alloc] initWithIdentifier:@"chat"] autorelease];
    chatTab.label = [MacShellLabels chatTabLabel];
    chatTab.view = chatView;
    [mainTabs_ addTabViewItem:chatTab];

    terminalViewContainer_ = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
    terminalTabs_ = [[[NSSegmentedControl alloc] initWithFrame:NSZeroRect] autorelease];
    terminalTabs_.segmentCount = 1;
    terminalTabs_.target = self;
    terminalTabs_.action = @selector(handleTerminalTabChange:);
    [terminalViewContainer_ addSubview:terminalTabs_];
    terminalMetaLabel_ = MakeLabel([MacShellLabels terminalMetaPlaceholder], TextColor(), BodyFont());
    [terminalViewContainer_ addSubview:terminalMetaLabel_];
    terminalModePopup_ = [[[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO] autorelease];
    [terminalModePopup_ addItemsWithTitles:[MacShellLabels terminalModeOptions]];
    [terminalModePopup_ selectItemWithTitle:@"Readable"];
    [terminalViewContainer_ addSubview:terminalModePopup_];
    terminalTraceButton_ = [[[NSButton alloc] initWithFrame:NSZeroRect] autorelease];
    terminalTraceButton_.buttonType = NSButtonTypeSwitch;
    terminalTraceButton_.title = [MacShellLabels terminalTraceLabel];
    terminalTraceButton_.target = self;
    terminalTraceButton_.action = @selector(handleTerminalTraceToggle:);
    [terminalViewContainer_ addSubview:terminalTraceButton_];
    terminalView_ = [[[WizardTeamTerminalView alloc] initWithFrame:NSZeroRect] autorelease];
    [terminalViewContainer_ addSubview:terminalView_];
    terminalInputField_ = MakeInputField(@"Send a follow-up to the selected agent.");
    [terminalViewContainer_ addSubview:terminalInputField_];
    terminalSendButton_ = MakeActionButton([MacShellLabels terminalSendLabel]);
    terminalSendButton_.target = self;
    terminalSendButton_.action = @selector(handleTerminalSend:);
    [terminalViewContainer_ addSubview:terminalSendButton_];
    NSTabViewItem* terminalTab = [[[NSTabViewItem alloc] initWithIdentifier:@"terminal"] autorelease];
    terminalTab.label = [MacShellLabels terminalsTabLabel];
    terminalTab.view = terminalViewContainer_;
    [mainTabs_ addTabViewItem:terminalTab];

    FlippedView* summaryView = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
    summaryRegion_ = [[[PlaceholderRegionView alloc] initWithTitle:[MacShellLabels summaryBodyTitle]
                                                        detailText:[MacShellLabels summaryWaitingText]] autorelease];
    [summaryView addSubview:summaryRegion_];
    summaryScrollView_ = MakeTextArea(&summaryTextView_, NO);
    [summaryRegion_.contentView addSubview:summaryScrollView_];
    NSTabViewItem* summaryTab = [[[NSTabViewItem alloc] initWithIdentifier:@"summary"] autorelease];
    summaryTab.label = [MacShellLabels summaryTabLabel];
    summaryTab.view = summaryView;
    [mainTabs_ addTabViewItem:summaryTab];

    statusStrip_ = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
    StylePanel(statusStrip_, StatusBackgroundColor(), WizardColor(0.0, 176.0, 190.0));
    [rootView_ addSubview:statusStrip_];
    leftStatusLabel_ = MakeLabel(@"", TextColor(), BodyFont());
    [statusStrip_ addSubview:leftStatusLabel_];
    middleStatusLabel_ = MakeLabel(@"", AccentColor(), BodyFont());
    [statusStrip_ addSubview:middleStatusLabel_];
    rightStatusLabel_ = MakeLabel(@"", DimColor(), BodyFont());
    rightStatusLabel_.alignment = NSTextAlignmentRight;
    [statusStrip_ addSubview:rightStatusLabel_];

    [self layoutShell];
}

- (void)layoutShell {
    NSRect bounds = rootView_.bounds;
    const CGFloat width = NSWidth(bounds);
    const CGFloat height = NSHeight(bounds);
    toolbarPanel_.frame = NSMakeRect(kMargin, kMargin, width - (kMargin * 2.0), kToolbarHeight);
    statusStrip_.frame = NSMakeRect(kMargin, height - kStatusHeight - 8.0, width - (kMargin * 2.0), kStatusHeight);
    const CGFloat contentTop = NSMaxY(toolbarPanel_.frame) + 14.0;
    const CGFloat contentBottom = NSMinY(statusStrip_.frame) - 12.0;
    const CGFloat contentHeight = MAX(280.0, contentBottom - contentTop);
    sidebarPanel_.frame = NSMakeRect(kMargin, contentTop, kSidebarWidth, contentHeight);
    mainTabs_.frame = NSMakeRect(NSMaxX(sidebarPanel_.frame) + 12.0,
                                 contentTop,
                                 width - NSMaxX(sidebarPanel_.frame) - (kMargin + 12.0),
                                 contentHeight);

    const CGFloat toolbarWidth = NSWidth(toolbarPanel_.frame);
    sessionTitleLabel_.frame = NSMakeRect(16.0, 12.0, toolbarWidth - 32.0, 22.0);
    promptScrollView_.frame = NSMakeRect(16.0, 48.0, toolbarWidth - 208.0, 72.0);
    restoreButton_.frame = NSMakeRect(toolbarWidth - 184.0, 48.0, 100.0, 72.0);
    goButton_.frame = NSMakeRect(toolbarWidth - 72.0, 48.0, 56.0, 72.0);
    teamModePopup_.frame = NSMakeRect(16.0, 138.0, 110.0, 28.0);
    launcherPopup_.frame = NSMakeRect(138.0, 138.0, 126.0, 28.0);
    fenrusPopup_.frame = NSMakeRect(276.0, 138.0, 126.0, 28.0);
    dangerousModeButton_.frame = NSMakeRect(416.0, 140.0, 140.0, 24.0);
    commandField_.frame = NSMakeRect(568.0, 138.0, toolbarWidth - 584.0, 28.0);

    const CGFloat sidebarInnerWidth = NSWidth(sidebarPanel_.frame) - 24.0;
    const CGFloat treeHeight = MAX(180.0, NSHeight(sidebarPanel_.frame) - kSidebarArtHeight - 28.0);
    sidebarScrollView_.frame = NSMakeRect(12.0, 12.0, sidebarInnerWidth, treeHeight);
    sidebarArtView_.frame = NSMakeRect(12.0, NSMaxY(sidebarScrollView_.frame) + 12.0, sidebarInnerWidth, kSidebarArtHeight);

    NSRect tabRect = [mainTabs_ contentRect];
    NSView* chatView = [[mainTabs_ tabViewItemAtIndex:0] view];
    NSView* summaryView = [[mainTabs_ tabViewItemAtIndex:2] view];
    chatView.frame = tabRect;
    terminalViewContainer_.frame = tabRect;
    summaryView.frame = tabRect;

    const CGFloat tabWidth = NSWidth(tabRect);
    const CGFloat tabHeight = NSHeight(tabRect);
    chatTranscriptScrollView_.frame = NSMakeRect(12.0, 12.0, tabWidth - 24.0, MAX(180.0, tabHeight - 92.0));
    chatInputField_.frame = NSMakeRect(12.0, tabHeight - 46.0, tabWidth - 108.0, 28.0);
    chatSendButton_.frame = NSMakeRect(tabWidth - 84.0, tabHeight - 46.0, 72.0, 28.0);

    terminalTabs_.frame = NSMakeRect(12.0, 12.0, MIN(460.0, tabWidth - 220.0), 28.0);
    terminalMetaLabel_.frame = NSMakeRect(12.0, 46.0, tabWidth - 300.0, 18.0);
    terminalModePopup_.frame = NSMakeRect(tabWidth - 248.0, 42.0, 108.0, 26.0);
    terminalTraceButton_.frame = NSMakeRect(tabWidth - 128.0, 42.0, 116.0, 22.0);
    terminalView_.frame = NSMakeRect(12.0, 76.0, tabWidth - 24.0, MAX(180.0, tabHeight - 162.0));
    terminalInputField_.frame = NSMakeRect(12.0, tabHeight - 46.0, tabWidth - 108.0, 28.0);
    terminalSendButton_.frame = NSMakeRect(tabWidth - 84.0, tabHeight - 46.0, 72.0, 28.0);

    summaryRegion_.frame = NSMakeRect(12.0, 12.0, tabWidth - 24.0, tabHeight - 24.0);
    [summaryRegion_ layoutSubtreeIfNeeded];
    summaryScrollView_.frame = summaryRegion_.contentView.bounds;

    leftStatusLabel_.frame = NSMakeRect(12.0, 6.0, 250.0, 18.0);
    middleStatusLabel_.frame = NSMakeRect((NSWidth(statusStrip_.frame) - 220.0) * 0.5, 6.0, 220.0, 18.0);
    rightStatusLabel_.frame = NSMakeRect(NSWidth(statusStrip_.frame) - 360.0, 6.0, 348.0, 18.0);
}

- (void)refreshFromShell {
    preview_ = shell_->preview();
    [treeItems_ release];
    treeItems_ = BuildSidebarTree(preview_.agents);
    [sidebarTreeView_ reloadData];
    [sidebarTreeView_ expandItem:nil expandChildren:YES];

    NSString* promptText = ToNSString(shell_->promptTextValue());
    if (![promptTextView_.string isEqualToString:promptText]) {
        promptTextView_.string = promptText;
    }
    NSString* chatInputText = ToNSString(shell_->chatInputTextValue());
    if (![chatInputField_.stringValue isEqualToString:chatInputText]) {
        chatInputField_.stringValue = chatInputText;
    }
    NSString* terminalInputText = ToNSString(shell_->terminalInputTextValue());
    if (![terminalInputField_.stringValue isEqualToString:terminalInputText]) {
        terminalInputField_.stringValue = terminalInputText;
    }
    sessionTitleLabel_.stringValue = ToNSString(preview_.session_title);
    [[self window] setTitle:[MacShellLabels windowTitleForSessionTitle:ToNSString(preview_.session_title)]];
    chatTranscriptView_.string = ToNSString(preview_.chat_transcript);
    summaryTextView_.string = ToNSString(preview_.summary);
    summaryRegion_.detailText = ToNSString(preview_.summary_detail);
    if (shell_->currentTabValue() >= 0 && shell_->currentTabValue() < mainTabs_.numberOfTabViewItems) {
        [mainTabs_ selectTabViewItemAtIndex:shell_->currentTabValue()];
    }

    NSMutableArray<NSString*>* labels = [NSMutableArray array];
    NSMutableArray<NSString*>* ids = [NSMutableArray array];
    CollectTerminalTabLabels(preview_.agents, labels, ids);
    if ([labels count] == 0) {
        [labels addObject:@"Erasmus"];
        [ids addObject:@"erasmus"];
    }
    [terminalAgentIds_ release];
    terminalAgentIds_ = [[NSArray alloc] initWithArray:ids];
    terminalTabs_.segmentCount = [labels count];
    NSInteger selected = 0;
    for (NSUInteger index = 0; index < [labels count]; ++index) {
        [terminalTabs_ setLabel:[labels objectAtIndex:index] forSegment:index];
        if (ToStdString([ids objectAtIndex:index]) == shell_->selectedTerminalAgentIdValue()) {
            selected = static_cast<NSInteger>(index);
        }
    }
    terminalTabs_.selectedSegment = selected;
    terminalTraceButton_.state = shell_->terminalShowLowSignal() ? NSControlStateValueOn
                                                                 : NSControlStateValueOff;
    terminalMetaLabel_.stringValue = [NSString stringWithFormat:@"%@  |  backend: %@",
                                      ToNSString(preview_.terminal_title),
                                      ToNSString(preview_.backend)];
    [terminalView_ configureWithTitle:ToNSString(preview_.terminal_title)
                             bodyText:ToNSString(preview_.terminal_body)];
    leftStatusLabel_.stringValue = ToNSString(shell_->leftStatus());
    middleStatusLabel_.stringValue = ToNSString(shell_->middleStatus());
    rightStatusLabel_.stringValue = ToNSString(shell_->rightStatus());
}

- (BOOL)confirmProjectTrustMessage:(NSString*)message title:(NSString*)title {
    NSAlert* alert = [[[NSAlert alloc] init] autorelease];
    alert.messageText = title ?: @"Trust Project";
    alert.informativeText = message ?: @"";
    [alert addButtonWithTitle:@"Trust"];
    [alert addButtonWithTitle:@"Cancel"];
    return [alert runModal] == NSAlertFirstButtonReturn;
}

- (void)syncInputsToShell {
    shell_->setPromptText(ToStdString(promptTextView_.string));
    shell_->setChatInputText(ToStdString(chatInputField_.stringValue));
    shell_->setTerminalInputText(ToStdString(terminalInputField_.stringValue));
    shell_->setCurrentTab((int)[mainTabs_ indexOfTabViewItem:mainTabs_.selectedTabViewItem]);
}

- (nullable NSString*)agentIdForSelectedTerminalSegment {
    NSInteger selected = MAX(0, terminalTabs_.selectedSegment);
    if (selected < 0 || selected >= (NSInteger)[terminalAgentIds_ count]) {
        return nil;
    }
    return [terminalAgentIds_ objectAtIndex:(NSUInteger)selected];
}

- (void)tickShell:(id)sender {
    (void)sender;
    [self syncInputsToShell];
    shell_->tick();
    [self refreshFromShell];
}

- (void)windowDidResize:(NSNotification*)notification {
    (void)notification;
    [self layoutShell];
}

- (void)windowWillClose:(NSNotification*)notification {
    (void)notification;
    shell_->persistRestoreState(true);
}

- (void)handleRestore:(id)sender {
    (void)sender;
    NSOpenPanel* panel = [NSOpenPanel openPanel];
    panel.title = [MacShellLabels restoreDialogTitle];
    panel.canChooseDirectories = NO;
    panel.canChooseFiles = YES;
    panel.allowedFileTypes = @[ @"json" ];
    if ([panel runModal] == NSModalResponseOK) {
        shell_->restoreFromPath(std::filesystem::path(ToStdString(panel.URL.path)));
        [self refreshFromShell];
    }
}

- (void)handleGo:(id)sender {
    (void)sender;
    [self syncInputsToShell];
    LaunchProfile profile = LaunchProfileFromUi(launcherPopup_.selectedItem.title,
                                                commandField_.stringValue,
                                                dangerousModeButton_.state == NSControlStateValueOn);
    team_app::mac::LaunchSettings settings;
    settings.run_mode = [teamModePopup_.titleOfSelectedItem isEqualToString:@"Simple"]
                            ? team_app::TeamRunMode::Simple
                            : team_app::TeamRunMode::Full;
    settings.default_profile = profile;
    if (![fenrusPopup_.titleOfSelectedItem isEqualToString:@"Default"]) {
        settings.fenrus_override = LaunchPresetFromPopupTitle(fenrusPopup_.titleOfSelectedItem);
    }
    shell_->setPromptText(ToStdString(promptTextView_.string));
    shell_->startTask(settings, ToStdString(promptTextView_.string));
    [self refreshFromShell];
}

- (void)handleChatSend:(id)sender {
    (void)sender;
    [self syncInputsToShell];
    shell_->sendChat(ToStdString(chatInputField_.stringValue));
    chatInputField_.stringValue = @"";
    [self refreshFromShell];
}

- (void)handleTerminalSend:(id)sender {
    (void)sender;
    [self syncInputsToShell];
    NSString* agentId = [self agentIdForSelectedTerminalSegment];
    std::string target = ToStdString(agentId);
    shell_->sendTerminal(target, ToStdString(terminalInputField_.stringValue));
    terminalInputField_.stringValue = @"";
    [self refreshFromShell];
}

- (void)handleTerminalTabChange:(id)sender {
    (void)sender;
    NSString* agentId = [self agentIdForSelectedTerminalSegment];
    shell_->setSelectedTerminalAgentId(ToStdString(agentId));
    [self refreshFromShell];
}

- (void)handleTerminalTraceToggle:(id)sender {
    (void)sender;
    shell_->setTerminalShowLowSignal(terminalTraceButton_.state == NSControlStateValueOn);
    [self refreshFromShell];
}

- (NSInteger)outlineView:(NSOutlineView*)outlineView numberOfChildrenOfItem:(id)item {
    (void)outlineView;
    return item == nil ? [treeItems_ count] : [[item children] count];
}

- (id)outlineView:(NSOutlineView*)outlineView child:(NSInteger)index ofItem:(id)item {
    (void)outlineView;
    return item == nil ? [treeItems_ objectAtIndex:(NSUInteger)index]
                       : [[item children] objectAtIndex:(NSUInteger)index];
}

- (BOOL)outlineView:(NSOutlineView*)outlineView isItemExpandable:(id)item {
    (void)outlineView;
    return [[item children] count] > 0;
}

- (NSView*)outlineView:(NSOutlineView*)outlineView viewForTableColumn:(NSTableColumn*)tableColumn item:(id)item {
    (void)tableColumn;
    NSTableCellView* cell = [outlineView makeViewWithIdentifier:@"AgentCell" owner:self];
    if (cell == nil) {
        cell = [[[NSTableCellView alloc] initWithFrame:NSMakeRect(0.0, 0.0, 220.0, 22.0)] autorelease];
        cell.identifier = @"AgentCell";
        NSTextField* label = MakeLabel(@"", TextColor(), MonoFont());
        label.frame = NSMakeRect(4.0, 2.0, 210.0, 18.0);
        [cell addSubview:label];
        cell.textField = label;
    }
    cell.textField.stringValue = [item title];
    return cell;
}

- (void)outlineViewSelectionDidChange:(NSNotification*)notification {
    NSOutlineView* outline = (NSOutlineView*)notification.object;
    id item = [outline itemAtRow:outline.selectedRow];
    if (item != nil) {
        shell_->setSelectedTerminalAgentId(ToStdString([item agentId]));
        [self refreshFromShell];
    }
}

@end

namespace team_app::mac {

bool ShellAdapter::confirmProjectTrust(const std::wstring& message,
                                       const std::wstring& title) {
    TeamAppWindowController* owner = owner_;
    if (owner == nil) {
        return false;
    }
    return [owner confirmProjectTrustMessage:ToNSString(wideToUtf8Portable(message))
                                       title:ToNSString(wideToUtf8Portable(title))];
}

void ShowMainWindow() {}

} // namespace team_app::mac
