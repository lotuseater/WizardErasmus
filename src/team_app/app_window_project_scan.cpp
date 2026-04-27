#include "app_window.h"

#include "resources.h"
#include "team_workflow_state.h"

#include <windows.h>

#include <cstdlib>
#include <filesystem>
#include <memory>
#include <string>
#include <thread>

#include <nlohmann/json.hpp>

using namespace team_app;

namespace {

using json = nlohmann::json;
using team_app::normalizeWhitespace;
using team_app::tailExcerpt;

constexpr int kProjectScanTimeoutMs = 15000;

// Mirrored in app_window_input.cpp for the WM_TEAM_CREATED lparam payload.
struct ProjectScanResult {
    unsigned long long generation = 0;
    bool ok = false;
    std::string summary;
    std::string error;
    std::string stderr_output;
};

unsigned long long envUnsignedLongLongOrDefault(const char* name, unsigned long long fallback) {
    const char* raw = std::getenv(name);
    if (!raw || !*raw) {
        return fallback;
    }
    try {
        return std::stoull(raw);
    } catch (...) {
        return fallback;
    }
}

} // namespace

void AppWindow::abandonProjectScanThread() {
    if (!project_scan_thread_.joinable()) {
        return;
    }

    // Discard the old result and let the worker finish in the background.
    // Joining here can block the message loop for the scanner timeout window.
    ++project_scan_generation_;
    project_scan_thread_.detach();
}

void AppWindow::startProjectScan(const std::string& reason) {
    if (wf_->target_project_path.empty()) {
        wf_->project_scan_status = "idle";
        return;
    }

    abandonProjectScanThread();

    std::filesystem::path repo_root = resolveRepoRoot();
    std::filesystem::path scanner_script = repo_root / "src" / "team_app" / "project_scanner.py";
    if (repo_root.empty() || !std::filesystem::exists(scanner_script)) {
        wf_->project_scan_status = "error";
        wf_->project_scan_error = "project scanner script not found";
        addChatLine(L"System", L"Project indexing failed: " + toWide(wf_->project_scan_error), kErrorColor);
        return;
    }

    wf_->project_scan_status = "running";
    wf_->project_scan_error.clear();
    unsigned long long project_scan_generation = ++project_scan_generation_;
    HWND notify = hwnd_;
    std::string project_path = wf_->target_project_path;
    std::string scanner_path = scanner_script.string();
    std::string repo_cwd = repo_root.string();
    unsigned long long scan_timeout_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_PROJECT_SCAN_TIMEOUT_MS",
        static_cast<unsigned long long>(kProjectScanTimeoutMs));

    if (!reason.empty()) {
        addChatLine(L"System", L"Retrying project indexing automatically.", kDimText);
    }

    project_scan_thread_ = std::thread([this, notify, project_path, scanner_path, repo_cwd, project_scan_generation, scan_timeout_ms]() {
        json input;
        input["action"] = "scan";
        input["project_path"] = project_path;
        auto scan = agents_.runPythonScript(scanner_path, input.dump(), static_cast<int>(scan_timeout_ms), repo_cwd);
        if (shutting_down_ || project_scan_generation != project_scan_generation_.load()) {
            return;
        }
        auto summary = std::make_unique<ProjectScanResult>();
        summary->generation = project_scan_generation;
        if (!scan.success) {
            if (scan.timed_out) {
                summary->error = "project scan timed out";
            } else if (!scan.stderr_output.empty()) {
                summary->error = tailExcerpt(normalizeWhitespace(scan.stderr_output), 240);
            } else if (scan.exit_code >= 0) {
                summary->error = "project scan exited with code " + std::to_string(scan.exit_code);
            } else {
                summary->error = "project scan failed to launch";
            }
        } else {
            try {
                auto parsed = json::parse(scan.json_output);
                json payload = parsed;
                std::string status = parsed.value("status", std::string{});
                if (status == "error") {
                    summary->error = parsed.value("msg", std::string{});
                    if (summary->error.empty()) {
                        summary->error = parsed.value("error", std::string{});
                    }
                    if (summary->error.empty()) {
                        summary->error = "project scan returned an error";
                    }
                } else if (status == "ok" && parsed.contains("data") && parsed["data"].is_object()) {
                    payload = parsed["data"];
                } else if (parsed.contains("ok") && parsed["ok"].is_boolean()) {
                    if (!parsed.value("ok", false)) {
                        if (parsed.contains("error") && parsed["error"].is_object()) {
                            summary->error = parsed["error"].value("message", std::string{});
                        }
                        if (summary->error.empty()) {
                            summary->error = "project scan returned an error";
                        }
                    } else if (parsed.contains("data") && parsed["data"].is_object()) {
                        payload = parsed["data"];
                    }
                }
                if (summary->error.empty()) {
                    if (!payload.contains("structure_summary") || !payload["structure_summary"].is_string()) {
                        summary->error = "project scan returned no structure summary";
                        if (!payload.empty()) {
                            summary->error += " | payload=" + tailExcerpt(normalizeWhitespace(payload.dump()), 180);
                        }
                    } else {
                        summary->ok = true;
                        summary->summary = payload["structure_summary"].get<std::string>();
                    }
                }
            } catch (const std::exception&) {
                summary->error = "project scan returned invalid JSON";
                std::string stdout_excerpt = tailExcerpt(normalizeWhitespace(scan.json_output), 180);
                if (!stdout_excerpt.empty()) {
                    summary->error += " | stdout=" + stdout_excerpt;
                }
                if (!scan.stderr_output.empty()) {
                    summary->error += " | stderr=" + tailExcerpt(normalizeWhitespace(scan.stderr_output), 180);
                }
            }
        }
        summary->stderr_output = scan.stderr_output;
        if (notify && IsWindow(notify)) {
            PostMessageW(notify, WM_TEAM_CREATED, 0, reinterpret_cast<LPARAM>(summary.release()));
        }
    });
}
