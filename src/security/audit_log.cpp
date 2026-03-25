#include "security/audit_log.h"

#include <format>
#include <chrono>

namespace wizard::security {

AuditLog::AuditLog(const std::filesystem::path& log_path)
    : file_(log_path, std::ios::app) {
    if (!file_.is_open()) {
        throw std::runtime_error(
            std::format("Failed to open audit log: {}", log_path.string()));
    }
}

AuditLog::~AuditLog() {
    if (file_.is_open()) {
        file_.flush();
    }
}

void AuditLog::logAllow(std::string_view tool_name, std::string_view target,
                        std::string_view details) {
    write("ALLOW", tool_name, target, details);
}

void AuditLog::logDeny(std::string_view tool_name, std::string_view target,
                       std::string_view reason) {
    write("DENY", tool_name, target, reason);
}

void AuditLog::logAskUser(std::string_view tool_name, std::string_view target,
                          bool user_approved) {
    write("ASK_USER", tool_name, target,
          user_approved ? "user_approved=true" : "user_approved=false");
}

void AuditLog::write(std::string_view verdict, std::string_view tool_name,
                     std::string_view target, std::string_view extra) {
    std::lock_guard lock(mutex_);
    auto ts = timestamp();

    if (extra.empty()) {
        file_ << std::format("[{}] {:8s} {} target=\"{}\"\n",
                             ts, verdict, tool_name, target);
    } else {
        file_ << std::format("[{}] {:8s} {} target=\"{}\" {}\n",
                             ts, verdict, tool_name, target, extra);
    }
    file_.flush();
}

std::string AuditLog::timestamp() const {
    auto now = std::chrono::system_clock::now();
    return std::format("{:%FT%TZ}", std::chrono::floor<std::chrono::seconds>(now));
}

} // namespace wizard::security
