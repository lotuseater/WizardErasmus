#include "cli/repl.h"

#include <iostream>
#include <string>
#include <fstream>
#include <format>

namespace wizard::cli {

void printHelp() {
    std::cout << "\n\033[1;33mCommands:\033[0m\n"
              << "  help          Show this help\n"
              << "  status        Show session info (messages, tool calls, tokens)\n"
              << "  tools         List registered tools\n"
              << "  audit [N]     Show last N audit log entries (default: 20)\n"
              << "  clear         Clear screen\n"
              << "  quit / exit   Exit Wizard Erasmus\n"
              << "\nAnything else is sent to the wizard as a message.\n" << std::endl;
}

void runRepl(core::Engine& engine) {
    std::cout << R"(
  __        ___                  _   _____
  \ \      / (_)______ _ _ __ __| | | ____|_ __ __ _ ___ _ __ ___  _   _ ___
   \ \ /\ / /| |_  / _` | '__/ _` | |  _| | '__/ _` / __| '_ ` _ \| | | / __|
    \ V  V / | |/ / (_| | | | (_| | | |___| | | (_| \__ \ | | | | | |_| \__ \
     \_/\_/  |_/___\__,_|_|  \__,_| |_____|_|  \__,_|___/_| |_| |_|\__,_|___/

)" << std::endl;

    std::cout << "Wizard Erasmus - Secure AI Coding Assistant" << std::endl;
    std::cout << std::format("Session: {}", engine.session().id) << std::endl;
    std::cout << std::format("Tools: {} registered", engine.toolRegistry().size()) << std::endl;
    std::cout << "Type \033[1;33mhelp\033[0m for commands, or just ask the wizard anything.\n" << std::endl;

    // Print tool events inline
    engine.addToolEventListener([](const core::ToolEvent& event) {
        const char* color = (event.verdict == "ALLOW") ? "\033[1;32m" :
                            (event.verdict == "DENY")  ? "\033[1;31m" :
                                                          "\033[1;33m";
        std::cout << std::format("\n  {}[{}]{} {} -> {}",
                                 color, event.verdict, "\033[0m",
                                 event.tool_name, event.target);
        std::cout.flush();
    });

    std::string line;
    while (true) {
        std::cout << "\033[1;36mYou>\033[0m ";
        if (!std::getline(std::cin, line)) {
            break;  // EOF
        }

        // Trim whitespace
        auto start = line.find_first_not_of(" \t\r\n");
        if (start == std::string::npos) continue;
        line = line.substr(start);
        auto end = line.find_last_not_of(" \t\r\n");
        if (end != std::string::npos) line = line.substr(0, end + 1);

        if (line.empty()) continue;

        if (line == "quit" || line == "exit") {
            std::cout << "\nFarewell, friend. The wizard rests.\n";
            break;
        }

        if (line == "help") {
            printHelp();
            continue;
        }

        if (line == "status") {
            const auto& s = engine.session();
            std::cout << std::format(
                "\n\033[1;33mSession:\033[0m {}\n"
                "Messages: {}  |  Tool calls: {}  |  Tokens used: {}\n\n",
                s.id, s.message_count, s.tool_calls, s.tokens_used);
            continue;
        }

        if (line == "tools") {
            std::cout << "\n\033[1;33mRegistered tools:\033[0m\n";
            auto tools_json = engine.toolRegistry().toClaudeToolsJson();
            for (const auto& tool : tools_json) {
                std::cout << std::format("  \033[1;36m{}\033[0m - {}\n",
                    tool.value("name", "?"),
                    tool.value("description", "").substr(0, 70));
            }
            std::cout << std::endl;
            continue;
        }

        if (line.starts_with("audit")) {
            int count = 20;
            if (line.size() > 6) {
                try { count = std::stoi(line.substr(6)); } catch (...) {}
            }

            std::cout << "\n\033[1;33mAudit log (last " << count << " entries):\033[0m\n";
            std::string audit_path = engine.auditLogPath();
            std::ifstream f(audit_path);
            if (!f.is_open()) {
                std::cout << "  (no audit log found at " << audit_path << ")\n\n";
                continue;
            }
            // Read all lines, show last N
            std::vector<std::string> lines;
            std::string audit_line;
            while (std::getline(f, audit_line)) {
                if (!audit_line.empty()) lines.push_back(audit_line);
            }
            int start_idx = std::max(0, static_cast<int>(lines.size()) - count);
            for (int i = start_idx; i < static_cast<int>(lines.size()); i++) {
                // Color-code ALLOW/DENY
                const auto& l = lines[i];
                if (l.find("ALLOW") != std::string::npos) {
                    std::cout << "  \033[32m" << l << "\033[0m\n";
                } else if (l.find("DENY") != std::string::npos) {
                    std::cout << "  \033[31m" << l << "\033[0m\n";
                } else {
                    std::cout << "  " << l << "\n";
                }
            }
            std::cout << std::endl;
            continue;
        }

        if (line == "clear") {
            std::cout << "\033[2J\033[H";
            continue;
        }

        // Process through the engine
        std::cout << "\033[1;33mWizard>\033[0m ";
        std::cout.flush();

        auto response = engine.processMessage(line);
        std::cout << response << "\n" << std::endl;
    }
}

} // namespace wizard::cli
