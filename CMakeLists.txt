cmake_minimum_required(VERSION 3.28)

# Toolchain selection must happen before project() on a fresh configure.
if(DEFINED ENV{VCPKG_ROOT} AND NOT DEFINED CMAKE_TOOLCHAIN_FILE)
    set(CMAKE_TOOLCHAIN_FILE "$ENV{VCPKG_ROOT}/scripts/buildsystems/vcpkg.cmake"
        CACHE FILEPATH "vcpkg toolchain file")
endif()

project(WizardErasmus VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

if(WIN32)
    add_executable(codex_resume_shim src/tools/codex_resume_shim.cpp)
    target_compile_definitions(codex_resume_shim PRIVATE
        WIN32_LEAN_AND_MEAN
        NOMINMAX
    )
    target_link_libraries(codex_resume_shim PRIVATE shell32)
endif()

# Phase J1: enable Link-Time Optimization for Release-style builds.
# CMake gates this behind a per-config check so Debug builds skip the
# extra link cost. Probed via include(CheckIPOSupported) so a missing
# /GL toolchain falls back gracefully.
include(CheckIPOSupported)
check_ipo_supported(RESULT _wizard_ipo_supported OUTPUT _wizard_ipo_output LANGUAGES CXX)
if(_wizard_ipo_supported)
    set(CMAKE_INTERPROCEDURAL_OPTIMIZATION_RELEASE TRUE)
    set(CMAKE_INTERPROCEDURAL_OPTIMIZATION_RELWITHDEBINFO TRUE)
    set(CMAKE_INTERPROCEDURAL_OPTIMIZATION_MINSIZEREL TRUE)
else()
    message(STATUS "IPO/LTO not supported by toolchain: ${_wizard_ipo_output}")
endif()

option(WIZARD_BUILD_TEAM_APP_ONLY "Build only the standalone Team App target" OFF)

if(NOT WIZARD_BUILD_TEAM_APP_ONLY)
    # Dependencies
    find_package(nlohmann_json CONFIG REQUIRED)
    find_package(spdlog CONFIG REQUIRED)
    find_package(yaml-cpp CONFIG REQUIRED)
    find_package(httplib CONFIG REQUIRED)
    find_package(OpenSSL REQUIRED)
    find_package(ixwebsocket CONFIG REQUIRED)
    find_package(unofficial-sqlite3 CONFIG REQUIRED)
    find_package(miniupnpc CONFIG REQUIRED)

    # Core library (shared between engine and tests)
    add_library(wizard_core STATIC
        src/core/engine.cpp
        src/core/instance_manager.cpp
        src/core/session.cpp
        src/core/config.cpp
        src/ai/claude_client.cpp
        src/ai/tool_registry.cpp
        src/ai/conversation.cpp
        src/security/governor.cpp
        src/security/hard_blocks.cpp
        src/security/allowlist.cpp
        src/security/audit_log.cpp
        src/security/url_classifier.cpp
        src/security/window_classifier.cpp
        src/automation/bridge.cpp
        src/automation/dab_contract.cpp
        src/automation/dab_subprocess.cpp
        src/tools/filesystem_tool.cpp
        src/tools/screenshot_tool.cpp
        src/tools/ui_interaction_tool.cpp
        src/tools/process_tool.cpp
        src/tools/subprocess_runner.cpp
        src/tools/code_tools.cpp
        src/tools/git_tools.cpp
        src/tools/analysis_tools.cpp
        src/tools/index_tools.cpp
        src/tools/memory_tools.cpp
        src/tools/codex_profile.cpp
        src/tools/python_proxy_tools.cpp
        src/tools/lsp_tools.cpp
        src/index/knowledge_base.cpp
        src/index/knowledge_seed.cpp
        src/index/cognitive_engine.cpp
        src/index/htn_planner.cpp
        src/tools/cognitive_tools.cpp
        src/tools/htn_tools.cpp
        src/lsp/lsp_client.cpp
        src/server/ws_server.cpp
        src/server/tool_dispatch_temp.cpp
        src/server/auth.cpp
        src/server/protocol.cpp
        src/server/upnp.cpp
        src/server/qrcodegen.cpp
        src/cli/repl.cpp
    )

    target_include_directories(wizard_core PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/src
    )

    target_link_libraries(wizard_core PUBLIC
        nlohmann_json::nlohmann_json
        spdlog::spdlog
        yaml-cpp::yaml-cpp
        httplib::httplib
        OpenSSL::SSL
        OpenSSL::Crypto
        ixwebsocket::ixwebsocket
        unofficial::sqlite3::sqlite3
        miniupnpc::miniupnpc
    )

    # CLI executable
    add_executable(wizard_erasmus src/main.cpp)
    target_link_libraries(wizard_erasmus PRIVATE wizard_core)

    # Wizard hooks dispatcher — one fast exe replacing ~35 per-message Python
    # hook cold-spawns. Native C++ handlers for ported hooks; transparent
    # fallback to the original .py for the rest. See src/mcp/hooks_cpp/.
    add_executable(wizard_hooks src/mcp/hooks_cpp/main.cpp)
    target_link_libraries(wizard_hooks PRIVATE nlohmann_json::nlohmann_json)
    if(WIN32)
        target_compile_definitions(wizard_hooks PRIVATE WIN32_LEAN_AND_MEAN NOMINMAX)
    endif()
    if(MSVC)
        target_compile_options(wizard_hooks PRIVATE /utf-8)
    endif()
endif()

# Team App (GUI on Windows/macOS, console on all platforms)
add_subdirectory(src/team_app)

# Tests
option(BUILD_TESTS "Build unit tests" ON)
if(BUILD_TESTS AND NOT WIZARD_BUILD_TEAM_APP_ONLY)
    find_package(Python3 COMPONENTS Interpreter REQUIRED)
    find_package(GTest CONFIG REQUIRED)
    enable_testing()

    add_executable(wizard_tests
        tests/unit/config_test.cpp
        tests/unit/governor_test.cpp
        tests/unit/hard_blocks_test.cpp
        tests/unit/instance_manager_test.cpp
        tests/unit/tool_registry_test.cpp
        tests/unit/protocol_test.cpp
        tests/unit/conversation_test.cpp
        tests/unit/filesystem_tool_test.cpp
        tests/unit/knowledge_base_test.cpp
        tests/unit/process_tool_test.cpp
        tests/unit/session_test.cpp
        tests/unit/python_proxy_tools_test.cpp
        tests/unit/tool_dispatch_temp_test.cpp
        tests/unit/ui_interaction_tool_test.cpp
        tests/unit/cognitive_engine_test.cpp
        tests/unit/htn_planner_test.cpp
        tests/unit/team_app_launch_args_test.cpp
        tests/integration/dab_bridge_test.cpp
    )
    if(WIN32 OR APPLE)
        # Phase B: production team_app sources are compiled once via the
        # team_app_core_obj OBJECT library (defined in src/team_app/CMakeLists.txt)
        # rather than re-listed here. console_shell.cpp and validation_helpers.cpp
        # remain direct sources because they are not used by wizard_team_app (GUI).
        target_sources(wizard_tests PRIVATE
            src/team_app/console_shell.cpp
            src/team_app/console_shell_internal.cpp
            src/team_app/console_shell_snapshots.cpp
            src/team_app/console_shell_failure_recovery.cpp
            src/team_app/validation_helpers.cpp
            tests/unit/team_app_automation_controller_test.cpp
            tests/unit/console_shell_test.cpp
            tests/unit/console_wrapper_cleanup_test.cpp
            tests/unit/console_snapshot_merge_test.cpp
            tests/unit/managed_terminal_semantics_test.cpp
            tests/unit/team_app_process_contract_test.cpp
            tests/unit/team_app_managed_terminal_registry_test.cpp
            tests/unit/environment_service_test.cpp
            tests/unit/launch_profile_utils_test.cpp
            tests/unit/local_environment_note_test.cpp
            tests/unit/session_restore_service_test.cpp
            tests/unit/team_app_shared_compile_guard_test.cpp
            tests/unit/team_app_team_types_test.cpp
            tests/unit/team_prompt_builder_test.cpp
            tests/unit/team_fenrus_bypass_test.cpp
            tests/unit/team_shell_presentation_test.cpp
            tests/unit/team_shell_preview_test.cpp
            tests/unit/task_project_path_test.cpp
            tests/unit/team_workflow_controller_test.cpp
            tests/unit/team_workflow_resume_test.cpp
            tests/unit/terminal_buffer_test.cpp
            tests/unit/validation_helpers_test.cpp
            tests/unit/team_app_launch_team_mode_test.cpp
        )
    endif()
    if(APPLE)
        target_sources(wizard_tests PRIVATE
            src/team_app_mac/agent_process_mac.cpp
            tests/unit/team_app_mac_session_test.cpp
        )
    endif()
    if(WIN32)
        target_sources(wizard_tests PRIVATE
            src/team_app/agent_process.cpp
            src/team_app/agent_process_command_lines.cpp
            src/team_app/agent_process_internal.cpp
            src/team_app/agent_process_stream_json.cpp
            tests/unit/team_app_agent_process_test.cpp
            tests/unit/team_app_win_cmdline_test.cpp
        )
    endif()
    target_link_libraries(wizard_tests PRIVATE
        wizard_core
        GTest::gtest
        GTest::gtest_main
    )
    if(TARGET team_app_core_obj)
        # Phase B: link the prebuilt platform-neutral object lib so test
        # edits do not recompile production team_app sources.
        target_link_libraries(wizard_tests PRIVATE team_app_core_obj)
        # Phase H1: tests-specific PCH adds GoogleTest on top of the
        # system+vcpkg headers. gtest macros parse slowly; precompiling
        # them is the single biggest test-compile win after Phase B.
        target_precompile_headers(wizard_tests PRIVATE
            "${CMAKE_CURRENT_SOURCE_DIR}/src/team_app/team_app_tests_pch.h"
        )
        if(MSVC)
            target_compile_options(wizard_tests PRIVATE /MP)
        endif()
        # The shared compile guard verifies that team_app shared headers do
        # not leak <windows.h>. Including the PCH (which has windows.h) would
        # defeat its detection mechanism — opt this single TU out of PCH.
        set_source_files_properties(
            tests/unit/team_app_shared_compile_guard_test.cpp
            PROPERTIES SKIP_PRECOMPILE_HEADERS ON
        )
    endif()
    if(TARGET wizard_team_app_console)
        add_dependencies(wizard_tests wizard_team_app_console)
    endif()
    if(WIN32 OR APPLE)
        target_include_directories(wizard_tests PRIVATE
            ${CMAKE_CURRENT_SOURCE_DIR}/src/team_app
        )
        target_compile_definitions(wizard_tests PRIVATE
            WIZARD_REPO_ROOT="${CMAKE_CURRENT_SOURCE_DIR}"
        )
        if(TARGET wizard_team_app_console)
            target_compile_definitions(wizard_tests PRIVATE
                WIZARD_TEAM_APP_CONSOLE_BINARY="$<TARGET_FILE:wizard_team_app_console>"
            )
        endif()
        if(TARGET wizard_team_app)
            target_compile_definitions(wizard_tests PRIVATE
                WIZARD_TEAM_APP_BINARY="$<TARGET_FILE:wizard_team_app>"
            )
        endif()
    endif()
    if(APPLE)
        target_include_directories(wizard_tests PRIVATE
            ${CMAKE_CURRENT_SOURCE_DIR}/src/team_app_mac
        )
        target_compile_options(wizard_tests PRIVATE -fno-char8_t)
    endif()
    if(WIN32)
        target_compile_definitions(wizard_tests PRIVATE
            NOMINMAX
            WIN32_LEAN_AND_MEAN
        )
    endif()
    include(GoogleTest)
    gtest_discover_tests(wizard_tests)

    add_test(
        NAME rebuild_team_app_script_test
        COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/python/rebuild_team_app_test.py
    )
endif()
