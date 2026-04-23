#include "console_shell.h"
#include "runtime_api.h"

#include <cstdlib>
#include <exception>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>

namespace {

void writeFatalLog(const std::string& message) {
    const char* run_dir = std::getenv("WIZARD_TEAM_APP_RUN_ARTIFACT_DIR");
    if (!run_dir || !*run_dir) {
        return;
    }
    std::error_code ec;
    const std::filesystem::path root = std::filesystem::u8path(run_dir);
    std::filesystem::create_directories(root, ec);
    std::ofstream out(root / "fatal_error.txt", std::ios::out | std::ios::trunc);
    if (!out) {
        return;
    }
    out << message << "\n";
}

} // namespace

int main(int argc, char** argv) {
    try {
        auto host = team_app::runtime::createRuntimeHost();
        team_app::ConsoleShell shell(std::move(host));
        return shell.run(argc, argv);
    } catch (const std::exception& e) {
        writeFatalLog(std::string("Fatal: ") + e.what());
        std::cerr << "Fatal: " << e.what() << "\n";
        return 1;
    }
}
