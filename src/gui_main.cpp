#include "core/engine.h"
#include "core/config.h"
#include "gui/gui_main.h"

#include <spdlog/spdlog.h>
#include <spdlog/sinks/stdout_color_sinks.h>

#include <windows.h>
#include <filesystem>

int WINAPI wWinMain(HINSTANCE hInstance, HINSTANCE, LPWSTR, int nCmdShow) {
    // Set up logging
    auto console = spdlog::stdout_color_mt("wizard");
    spdlog::set_default_logger(console);
    spdlog::set_level(spdlog::level::info);

    try {
        // Find config relative to executable
        std::filesystem::path exe_path;
        wchar_t buf[MAX_PATH];
        if (GetModuleFileNameW(nullptr, buf, MAX_PATH)) {
            exe_path = std::filesystem::path(buf).parent_path();
        }

        std::string config_path = "config/default.yaml";
        if (std::filesystem::exists(exe_path / "config" / "default.yaml")) {
            config_path = (exe_path / "config" / "default.yaml").string();
        }

        auto config = wizard::core::loadConfig(config_path);

        // Engine works without API key — uses Claude CLI subprocess
        auto engine = std::make_shared<wizard::core::Engine>(config);

        wizard::gui::MainWindow window(engine);
        return window.run(hInstance, nCmdShow);

    } catch (const std::exception& e) {
        MessageBoxA(nullptr, e.what(), "Wizard Erasmus Error", MB_OK | MB_ICONERROR);
        return 1;
    }
}
