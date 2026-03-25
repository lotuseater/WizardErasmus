#include "cli/repl.h"

#include <iostream>
#include <string>
#include <format>

namespace wizard::cli {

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
    std::cout << std::format("Tools: {}", engine.toolRegistry().size()) << std::endl;
    std::cout << "Type 'quit' or 'exit' to leave. Type 'status' for session info.\n" << std::endl;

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

        if (line == "status") {
            const auto& s = engine.session();
            std::cout << std::format(
                "\nSession: {}\nMessages: {}\nTool calls: {}\nTokens used: {}\n\n",
                s.id, s.message_count, s.tool_calls, s.tokens_used);
            continue;
        }

        if (line == "clear") {
            // Clear screen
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
