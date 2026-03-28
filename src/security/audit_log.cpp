#include "security/audit_log.h"

#include <chrono>
#include <ctime>
#include <sstream>
#include <iomanip>

namespace wizard::security {

AuditLog::AuditLog(const std::filesystem::path& log_path)
    : file_(log_path, std::ios::app) {
    if (!file_.is_open()) {
        throw std::runtime_error(
            "Failed to open audit log: " + log_path.string());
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

void AuditLog::logPrediction(std::string_view action, double confidence_db,
                             std::string_view domain) {
    std::string detail = "confidence_db=" + std::to_string(confidence_db);
    if (!domain.empty()) {
        detail += " domain=";
        detail += domain;
    }
    write("PREDICT", action, "", detail);
}

void AuditLog::logOutcome(std::string_view action, bool success,
                          std::string_view details) {
    std::string detail = success ? "outcome=success" : "outcome=failure";
    if (!details.empty()) {
        detail += " ";
        detail += details;
    }
    write("OUTCOME", action, "", detail);
}

void AuditLog::write(std::string_view verdict, std::string_view tool_name,
                     std::string_view target, std::string_view extra) {
    std::lock_guard lock(mutex_);
    auto ts = timestamp();

    file_ << "[" << ts << "] ";
    file_.width(8);
    file_ << std::left << verdict << " " << tool_name
          << " target=\"" << target << "\"";
    if (!extra.empty()) {
        file_ << " " << extra;
    }
    file_ << "\n";
    file_.flush();
}

std::string AuditLog::timestamp() const {
    auto now = std::chrono::system_clock::now();
    auto time_t = std::chrono::system_clock::to_time_t(now);
    std::tm tm_buf{};
#ifdef _WIN32
    gmtime_s(&tm_buf, &time_t);
#else
    gmtime_r(&time_t, &tm_buf);
#endif
    std::ostringstream oss;
    oss << std::put_time(&tm_buf, "%FT%TZ");
    return oss.str();
}

} // namespace wizard::security
