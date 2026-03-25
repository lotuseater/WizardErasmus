#pragma once

#include <string>
#include <vector>
#include <memory>
#include <expected>

#include "hard_blocks.h"
#include "allowlist.h"
#include "audit_log.h"
#include "url_classifier.h"
#include "window_classifier.h"

namespace wizard::security {

enum class ActionVerdict {
    Allow,
    AllowLogged,
    DenySilent,
    DenyExplain,
    AskUser
};

struct VerdictResult {
    ActionVerdict verdict;
    std::string reason;
    std::string category;  // e.g. "filesystem", "window", "process", "url"
};

struct ToolCall {
    std::string tool_name;
    std::string target;          // path, window title, URL, command, etc.
    std::vector<std::string> args;
    std::string raw_json;        // original JSON from Claude
};

class Governor {
public:
    Governor(std::shared_ptr<Allowlist> allowlist,
             std::shared_ptr<AuditLog> audit_log);

    VerdictResult check(const ToolCall& call) const;

    // Convenience: check and log in one call
    VerdictResult checkAndLog(const ToolCall& call);

private:
    VerdictResult checkFilesystem(const ToolCall& call) const;
    VerdictResult checkWindow(const ToolCall& call) const;
    VerdictResult checkProcess(const ToolCall& call) const;
    VerdictResult checkUrl(const ToolCall& call) const;

    std::string categorize(const std::string& tool_name) const;

    HardBlocks hard_blocks_;
    std::shared_ptr<Allowlist> allowlist_;
    std::shared_ptr<AuditLog> audit_log_;
    UrlClassifier url_classifier_;
    WindowClassifier window_classifier_;
};

} // namespace wizard::security
