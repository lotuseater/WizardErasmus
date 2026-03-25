#include "core/engine.h"
#include "core/config.h"
#include "cli/repl.h"

#include <spdlog/spdlog.h>
#include <spdlog/sinks/stdout_color_sinks.h>

#include <filesystem>
#include <iostream>
#include <string>

int main(int argc, char* argv[]) {
    // Set up logging
    auto console = spdlog::stdout_color_mt("wizard");
    spdlog::set_default_logger(console);
    spdlog::set_level(spdlog::level::info);

    // Parse command line
    std::string config_path = "config/default.yaml";
    bool verbose = false;

    for (int i = 1; i < argc; i++) {
        std::string arg = argv[i];
        if (arg == "--config" || arg == "-c") {
            if (i + 1 < argc) config_path = argv[++i];
        } else if (arg == "--verbose" || arg == "-v") {
            verbose = true;
        } else if (arg == "--help" || arg == "-h") {
            std::cout << "Wizard Erasmus - Secure AI Coding Assistant\n\n"
                      << "Usage: wizard_erasmus [options]\n\n"
                      << "Options:\n"
                      << "  -c, --config <path>  Config file (default: config/default.yaml)\n"
                      << "  -v, --verbose        Verbose logging\n"
                      << "  -h, --help           Show this help\n";
            return 0;
        }
    }

    if (verbose) {
        spdlog::set_level(spdlog::level::debug);
    }

    try {
        // Load config
        auto config = wizard::core::loadConfig(config_path);

        // Create engine
        wizard::core::Engine engine(config);

        // Run REPL
        wizard::cli::runRepl(engine);

    } catch (const std::exception& e) {
        spdlog::error("Fatal error: {}", e.what());
        return 1;
    }

    return 0;
}
