#include "agent_process_mac.h"

#include <memory>

namespace team_app::runtime {

namespace {

class MacRuntimeHost final : public Host {
public:
    MacRuntimeHost()
        : manager_(team_app::mac::createSessionManager()) {}

    [[nodiscard]] SessionOpenResult createSession(
        const SessionCreateRequest& request) override {
        return manager_->createSession(request);
    }

    [[nodiscard]] SessionOpenResult restoreSession(const nlohmann::json& session_state) override {
        return manager_->restoreSession(session_state);
    }

    [[nodiscard]] Session* findSession(std::string_view id) override {
        return manager_->findSession(id);
    }

    [[nodiscard]] Session* findLatestSessionByPrefix(std::string_view prefix) override {
        return manager_->findLatestSessionByPrefix(prefix);
    }

    [[nodiscard]] std::vector<Session*> allSessions() override {
        return manager_->allSessions();
    }

    void pollOutput(const OutputCallback& on_output) override {
        manager_->pollOutput(on_output);
    }

    void killAll() override { manager_->killAll(); }
    void clearAll() override { manager_->clearAll(); }

private:
    std::unique_ptr<team_app::mac::SessionManager> manager_;
};

} // namespace

std::unique_ptr<Host> createRuntimeHost() {
    return std::make_unique<MacRuntimeHost>();
}

std::unique_ptr<Host> createRuntimeHost(::AgentManager&) {
    return std::make_unique<MacRuntimeHost>();
}

} // namespace team_app::runtime
