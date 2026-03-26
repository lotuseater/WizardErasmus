#pragma once

#include "core/engine.h"

#include <string>

namespace wizard::cli {

// Run the interactive REPL (Read-Eval-Print Loop)
void runRepl(core::Engine& engine);

// Print available REPL commands
void printHelp();

} // namespace wizard::cli
