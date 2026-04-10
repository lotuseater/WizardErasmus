#pragma once

#include <string>

enum class LaunchPreset {
    ClaudeCode,
    Codex,
    ClaudeLegacy,
    CustomLegacy,
    Gemini,
};

enum class SessionBackend {
    ConPty,
    LegacyPipe,
    StreamJson,
};

enum class WizardBridgeMode {
    SafeFiltered,
    Broad,
};

struct LaunchProfile {
    LaunchPreset preset = LaunchPreset::ClaudeCode;
    bool use_default = true;
    bool follow_default_launcher = false;
    std::string command;
    std::string args;
    std::string model;
    std::string reasoning_effort;
    std::string cwd;
    bool dangerous_mode = true;
    SessionBackend interactive_backend = SessionBackend::ConPty;
    WizardBridgeMode wizard_bridge_mode = WizardBridgeMode::SafeFiltered;
};
