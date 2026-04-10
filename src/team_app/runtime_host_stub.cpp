#include "runtime_api.h"

#include <memory>
#include <string>

namespace team_app::runtime {

namespace {

UnsupportedOrGovernedResult unsupportedStubOperation(Operation operation,
                                                     std::string code,
                                                     std::string feature,
                                                     std::string summary,
                                                     std::string detail) {
    UnsupportedOrGovernedResult issue;
    issue.operation = operation;
    issue.code = std::move(code);
    issue.feature = std::move(feature);
#if defined(__APPLE__)
    issue.platform = "macOS";
#elif defined(__linux__)
    issue.platform = "Linux";
#else
    issue.platform = "unknown";
#endif
    issue.summary = std::move(summary);
    issue.detail = std::move(detail);
    issue.retryable = false;
    issue.requires_user_action = true;
    return issue;
}

class StubRuntimeHost final : public Host {
public:
    [[nodiscard]] SessionOpenResult createSession(const SessionCreateRequest&) override {
        return {
            nullptr,
            OperationResult::unsupported(unsupportedStubOperation(
                Operation::CreateSession,
                "RUNTIME_NOT_IMPLEMENTED",
                "team runtime host",
                "Console runtime host is a stub on this platform.",
                "Implement a real Host backed by subprocess management for this OS.")),
        };
    }

    [[nodiscard]] SessionOpenResult restoreSession(const nlohmann::json&) override {
        return {
            nullptr,
            OperationResult::unsupported(unsupportedStubOperation(
                Operation::RestoreSession,
                "RUNTIME_NOT_IMPLEMENTED",
                "restored team runtime session",
                "Console restore is a stub on this platform.",
                "Implement restoreSession() for this OS before enabling resume.")),
        };
    }

    [[nodiscard]] Session* findSession(std::string_view) override { return nullptr; }
    [[nodiscard]] Session* findLatestSessionByPrefix(std::string_view) override { return nullptr; }
    [[nodiscard]] std::vector<Session*> allSessions() override { return {}; }
    void pollOutput(const OutputCallback&) override {}
    void killAll() override {}
    void clearAll() override {}
};

} // namespace

std::unique_ptr<Host> createRuntimeHost() {
    return std::make_unique<StubRuntimeHost>();
}

std::unique_ptr<Host> createRuntimeHost(::AgentManager&) {
    return std::make_unique<StubRuntimeHost>();
}

} // namespace team_app::runtime
