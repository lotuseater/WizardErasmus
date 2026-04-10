#include "runtime_api.h"

#include <memory>
#include <string>

namespace team_app::runtime {

namespace {

UnsupportedOrGovernedResult unsupportedMacOperation(Operation operation,
                                                    std::string code,
                                                    std::string feature,
                                                    std::string summary,
                                                    std::string detail) {
    UnsupportedOrGovernedResult issue;
    issue.operation = operation;
    issue.code = std::move(code);
    issue.feature = std::move(feature);
    issue.platform = "macOS";
    issue.summary = std::move(summary);
    issue.detail = std::move(detail);
    issue.retryable = false;
    issue.requires_user_action = true;
    return issue;
}

class MacRuntimeHost final : public Host {
public:
    [[nodiscard]] SessionOpenResult createSession(const SessionCreateRequest&) override {
        return {
            nullptr,
            OperationResult::unsupported(unsupportedMacOperation(
                Operation::CreateSession,
                "MAC_RUNTIME_NOT_IMPLEMENTED",
                "team runtime host",
                "Wizard Team App macOS runtime host is still a stub.",
                "Replace src/team_app_mac/runtime_host_mac.cpp with a real Host implementation backed by macOS agent sessions.")),
        };
    }

    [[nodiscard]] SessionOpenResult restoreSession(const nlohmann::json&) override {
        return {
            nullptr,
            OperationResult::unsupported(unsupportedMacOperation(
                Operation::RestoreSession,
                "MAC_RUNTIME_NOT_IMPLEMENTED",
                "restored team runtime session",
                "Wizard Team App macOS restore runtime path is still a stub.",
                "Hook restoreSession() up to the macOS session manager before enabling resume on AppKit.")),
        };
    }

    [[nodiscard]] Session* findSession(std::string_view) override {
        return nullptr;
    }

    [[nodiscard]] Session* findLatestSessionByPrefix(std::string_view) override {
        return nullptr;
    }

    [[nodiscard]] std::vector<Session*> allSessions() override {
        return {};
    }

    void pollOutput(const OutputCallback&) override {}
    void killAll() override {}
    void clearAll() override {}
};

} // namespace

std::unique_ptr<Host> createRuntimeHost() {
    return std::make_unique<MacRuntimeHost>();
}

std::unique_ptr<Host> createRuntimeHost(::AgentManager&) {
    return std::make_unique<MacRuntimeHost>();
}

} // namespace team_app::runtime
