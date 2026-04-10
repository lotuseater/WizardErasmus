#pragma once

#include "runtime_api.h"
#include "team_shell_preview.h"

#include <memory>

namespace team_app::mac {

using AgentPreview = team_app::AgentPreview;
using SessionPreview = team_app::SessionPreview;

SessionPreview makeInitialSessionPreview();

class SessionManager {
public:
    virtual ~SessionManager() = default;

    [[nodiscard]] virtual runtime::SessionOpenResult createSession(
        const runtime::SessionCreateRequest& request) = 0;
    [[nodiscard]] virtual runtime::SessionOpenResult restoreSession(
        const nlohmann::json& session_state) = 0;
    [[nodiscard]] virtual runtime::Session* findSession(std::string_view id) = 0;
    [[nodiscard]] virtual runtime::Session* findLatestSessionByPrefix(std::string_view prefix) = 0;
    [[nodiscard]] virtual std::vector<runtime::Session*> allSessions() = 0;
    virtual void pollOutput(const runtime::OutputCallback& on_output) = 0;
    virtual void killAll() = 0;
    virtual void clearAll() = 0;
};

[[nodiscard]] std::unique_ptr<SessionManager> createSessionManager();

} // namespace team_app::mac
