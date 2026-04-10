#include "console_shell.h"
#include "runtime_api.h"

#include <exception>
#include <iostream>
#include <memory>

int main(int argc, char** argv) {
    try {
        auto host = team_app::runtime::createRuntimeHost();
        team_app::ConsoleShell shell(std::move(host));
        return shell.run(argc, argv);
    } catch (const std::exception& e) {
        std::cerr << "Fatal: " << e.what() << "\n";
        return 1;
    }
}
