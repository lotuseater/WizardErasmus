#pragma once

#include <string>
#include <string_view>
#include <fstream>
#include <mutex>
#include <filesystem>
#include <chrono>

namespace wizard::security {

class AuditLog {
public:
    explicit AuditLog(const std::filesystem::path& log_path);
    ~AuditLog();

    void logAllow(std::string_view tool_name, std::string_view target,
                  std::string_view details = "");
    void logDeny(std::string_view tool_name, std::string_view target,
                 std::string_view reason);
    void logAskUser(std::string_view tool_name, std::string_view target,
                    bool user_approved);

    // Calibration tracking: log predicted confidence vs actual outcome
    void logPrediction(std::string_view action, double confidence_db,
                       std::string_view domain = "");
    void logOutcome(std::string_view action, bool success,
                    std::string_view details = "");

private:
    void write(std::string_view verdict, std::string_view tool_name,
               std::string_view target, std::string_view extra);
    std::string timestamp() const;

    std::ofstream file_;
    std::mutex mutex_;
};

} // namespace wizard::security
