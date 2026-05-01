cmake_minimum_required(VERSION 3.20)

if(DEFINED ENV{VCPKG_ROOT} AND NOT DEFINED CMAKE_TOOLCHAIN_FILE)
    set(CMAKE_TOOLCHAIN_FILE "$ENV{VCPKG_ROOT}/scripts/buildsystems/vcpkg.cmake"
        CACHE FILEPATH "vcpkg toolchain file")
endif()

if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
    if(APPLE)
        project(WizardTeamApp LANGUAGES CXX OBJCXX)
    else()
        project(WizardTeamApp LANGUAGES CXX)
    endif()
endif()

## Phase B: platform-neutral sources go through team_app_core_obj OBJECT lib
## (defined below). These are used by ALL consumers — wizard_team_app,
## wizard_team_app_console, and wizard_tests — so editing a test stops
## recompiling production code, and shared sources only build once.
set(team_app_core_obj_sources
    console_wrapper_cleanup.cpp
    console_snapshot_merge.cpp
    launch_profile_utils.cpp
    local_environment_note.cpp
    managed_terminal_registry.cpp
    platform_utils.cpp
    task_project_path.cpp
    team_shell_presentation.cpp
    team_prompt_builder.cpp
    team_shell_preview.cpp
    team_workflow_controller.cpp
    team_workflow_dispatch.cpp
    team_workflow_directives.cpp
    team_workflow_phases.cpp
    team_workflow_planning_graph.cpp
    team_workflow_oversight.cpp
    team_workflow_resume.cpp
    team_workflow_review_decisions.cpp
    team_workflow_review_gates.cpp
    team_workflow_review_record.cpp
    team_workflow_status.cpp
    team_workflow_validation.cpp
    automation_controller.cpp
    automation_controller_internal.cpp
    automation_controller_snapshots.cpp
    environment_service.cpp
    session_restore_service.cpp
    terminal_buffer.cpp
)

set(team_app_windows_sources
    main.cpp
    team_app.rc
    app_window.cpp
    app_window_artifact_recovery.cpp
    app_window_input.cpp
    app_window_instance_automation.cpp
    app_window_instance_launch.cpp
    app_window_lifecycle.cpp
    app_window_notify.cpp
    app_window_timers.cpp
    app_window_task_start.cpp
    app_window_project_scan.cpp
    app_window_sidebar_art.cpp
    app_window_agent_lifecycle.cpp
    app_window_agent_status.cpp
    app_window_console_runtime.cpp
    app_window_console_sync.cpp
    app_window_console_apply.cpp
    app_window_deferred_refresh.cpp
    app_window_rebuild.cpp
    app_window_automation_controls.cpp
    app_window_resume.cpp
    app_window_session.cpp
    app_window_snapshot.cpp
    app_window_terminal.cpp
    app_window_terminal_selection.cpp
    app_window_restore.cpp
    app_window_layout.cpp
    app_window_rendering.cpp
    app_window_followup.cpp
    app_window_oversight.cpp
    app_window_workflow_delegate.cpp
    app_window_workflow_events.cpp
    app_window_workflow_apply.cpp
    app_window_ui_creation.cpp  # Phase E1.1
    app_window_profile.cpp      # Phase E1.2
    app_window_prompt_completion.cpp
    document_model.cpp
    document_view.cpp
    agent_process.cpp
    agent_process_command_lines.cpp
    agent_process_internal.cpp
    agent_process_stream_json.cpp
    runtime_host_win.cpp
    terminal_control.cpp
)

set(team_app_macos_sources
    ../team_app_mac/AppDelegate.mm
    ../team_app_mac/MacShellLabels.mm
    ../team_app_mac/PlaceholderRegionView.mm
    ../team_app_mac/main.mm
    ../team_app_mac/app_window_mac.mm
    ../team_app_mac/terminal_view_mac.mm
    ../team_app_mac/agent_process_mac.cpp
    ../team_app_mac/runtime_host_mac.cpp
)

set(team_app_macos_support_files
    ../team_app_mac/AppDelegate.h
    ../team_app_mac/MacShellLabels.h
    ../team_app_mac/PlaceholderRegionView.h
    ../team_app_mac/agent_process_mac.h
    ../team_app_mac/app_window_mac.h
    ../team_app_mac/terminal_view_mac.h
    ../team_app_mac/Info.plist.in
)

set(team_app_console_sources
    validation_helpers.cpp
    console_shell.cpp
    console_shell_internal.cpp
    console_shell_snapshots.cpp
    console_shell_failure_recovery.cpp
    main_console.cpp
)

set(team_app_console_runtime_sources)
if(WIN32)
    list(APPEND team_app_console_runtime_sources
        agent_process.cpp
        agent_process_command_lines.cpp
        agent_process_internal.cpp
        agent_process_stream_json.cpp
        runtime_host_win.cpp
    )
elseif(APPLE)
    list(APPEND team_app_console_runtime_sources
        ../team_app_mac/agent_process_mac.cpp
        ../team_app_mac/runtime_host_mac.cpp
    )
else()
    list(APPEND team_app_console_runtime_sources
        runtime_host_stub.cpp
    )
endif()

if(NOT TARGET nlohmann_json::nlohmann_json)
    find_package(nlohmann_json CONFIG REQUIRED)
endif()

# Phase B: platform-neutral OBJECT library. Consumed by wizard_team_app,
# wizard_team_app_console, and wizard_tests via $<TARGET_OBJECTS:team_app_core_obj>.
add_library(team_app_core_obj OBJECT ${team_app_core_obj_sources})
target_include_directories(team_app_core_obj PUBLIC ${CMAKE_CURRENT_SOURCE_DIR})
target_compile_features(team_app_core_obj PUBLIC cxx_std_23)
target_link_libraries(team_app_core_obj PUBLIC nlohmann_json::nlohmann_json)
target_precompile_headers(team_app_core_obj PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/team_app_pch.h"
)
if(MSVC)
    # Phase H5: /Zc:inline strips unreferenced inline functions (smaller .obj,
    # faster link). /Zc:preprocessor enables MSVC's conformant C preprocessor.
    target_compile_options(team_app_core_obj PRIVATE /bigobj /MP /Zc:inline /Zc:preprocessor)
endif()
if(WIN32)
    target_compile_definitions(team_app_core_obj PUBLIC
        _CRT_SECURE_NO_WARNINGS
        NOMINMAX
        WIN32_LEAN_AND_MEAN
        UNICODE
        _UNICODE
    )
elseif(APPLE)
    target_compile_definitions(team_app_core_obj PUBLIC
        WIZARD_TEAM_APP_MACOS=1
    )
    target_compile_options(team_app_core_obj PRIVATE -fno-char8_t)
endif()

if(WIN32)

    add_executable(wizard_team_app WIN32
        ${team_app_windows_sources}
    )
    target_link_libraries(wizard_team_app PRIVATE team_app_core_obj)
    set_target_properties(wizard_team_app PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}"
        RUNTIME_OUTPUT_DIRECTORY_DEBUG "${CMAKE_BINARY_DIR}"
        RUNTIME_OUTPUT_DIRECTORY_RELEASE "${CMAKE_BINARY_DIR}"
        RUNTIME_OUTPUT_DIRECTORY_RELWITHDEBINFO "${CMAKE_BINARY_DIR}"
        RUNTIME_OUTPUT_DIRECTORY_MINSIZEREL "${CMAKE_BINARY_DIR}"
    )
elseif(APPLE)
    set(team_app_missing_macos_files "")
    foreach(source IN LISTS team_app_macos_sources team_app_macos_support_files)
        if(NOT EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/${source}")
            list(APPEND team_app_missing_macos_files "${source}")
        endif()
    endforeach()
    if(team_app_missing_macos_files)
        string(JOIN "\n  " team_app_missing_macos_files_text ${team_app_missing_macos_files})
        message(FATAL_ERROR
            "wizard_team_app macOS build requires the concrete AppKit source set:\n"
            "  ${team_app_missing_macos_files_text}")
    endif()

    enable_language(OBJCXX)

    add_executable(wizard_team_app MACOSX_BUNDLE
        ${team_app_macos_sources}
        ${team_app_macos_support_files}
    )
    target_link_libraries(wizard_team_app PRIVATE team_app_core_obj)
    set_target_properties(wizard_team_app PROPERTIES
        OUTPUT_NAME "wizard_team_app"
        RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}"
        RUNTIME_OUTPUT_DIRECTORY_DEBUG "${CMAKE_BINARY_DIR}"
        RUNTIME_OUTPUT_DIRECTORY_RELEASE "${CMAKE_BINARY_DIR}"
        RUNTIME_OUTPUT_DIRECTORY_RELWITHDEBINFO "${CMAKE_BINARY_DIR}"
        RUNTIME_OUTPUT_DIRECTORY_MINSIZEREL "${CMAKE_BINARY_DIR}"
        MACOSX_BUNDLE_BUNDLE_NAME "Wizard Team App"
        MACOSX_BUNDLE_GUI_IDENTIFIER "com.wizarderasmus.teamapp"
        MACOSX_BUNDLE_INFO_PLIST "${CMAKE_CURRENT_SOURCE_DIR}/../team_app_mac/Info.plist.in"
    )
endif()

add_executable(wizard_team_app_console
    ${team_app_console_sources}
    ${team_app_console_runtime_sources}
)
target_link_libraries(wizard_team_app_console PRIVATE team_app_core_obj)
set_target_properties(wizard_team_app_console PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}"
    RUNTIME_OUTPUT_DIRECTORY_DEBUG "${CMAKE_BINARY_DIR}"
    RUNTIME_OUTPUT_DIRECTORY_RELEASE "${CMAKE_BINARY_DIR}"
    RUNTIME_OUTPUT_DIRECTORY_RELWITHDEBINFO "${CMAKE_BINARY_DIR}"
    RUNTIME_OUTPUT_DIRECTORY_MINSIZEREL "${CMAKE_BINARY_DIR}"
)

target_include_directories(wizard_team_app_console PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
)

if(TARGET wizard_team_app)
    target_include_directories(wizard_team_app PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}
    )
endif()

if(APPLE AND TARGET wizard_team_app)
    target_include_directories(wizard_team_app PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/../team_app_mac
    )
endif()

if(APPLE)
    target_include_directories(wizard_team_app_console PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/../team_app_mac
    )
    target_compile_options(wizard_team_app_console PRIVATE -fno-char8_t)
    if(TARGET wizard_team_app)
        target_compile_options(wizard_team_app PRIVATE -fno-char8_t)
    endif()
endif()

target_compile_features(wizard_team_app_console PRIVATE cxx_std_23)
if(TARGET wizard_team_app)
    target_compile_features(wizard_team_app PRIVATE cxx_std_23)
endif()

if(MSVC)
    # Phase H5: see team_app_core_obj target above for flag rationale.
    target_compile_options(wizard_team_app_console PRIVATE /bigobj /MP /Zc:inline /Zc:preprocessor)
    if(TARGET wizard_team_app)
        target_compile_options(wizard_team_app PRIVATE /bigobj /MP /Zc:inline /Zc:preprocessor)
    endif()
endif()

# Phase A: precompiled header. Contents in team_app_pch.h are STRICTLY
# system / vcpkg headers (no project headers) so an edit to any project
# .h does not invalidate the PCH. See docs/team_app_compilation_refactor_plan.md.
target_precompile_headers(wizard_team_app_console PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/team_app_pch.h"
)
if(TARGET wizard_team_app)
    target_precompile_headers(wizard_team_app PRIVATE
        "${CMAKE_CURRENT_SOURCE_DIR}/team_app_pch.h"
    )
endif()

if(WIN32)
    target_compile_definitions(wizard_team_app_console PRIVATE
        _CRT_SECURE_NO_WARNINGS
        NOMINMAX
        WIN32_LEAN_AND_MEAN
        UNICODE
        _UNICODE
    )
    if(TARGET wizard_team_app)
        target_compile_definitions(wizard_team_app PRIVATE
            _CRT_SECURE_NO_WARNINGS
            NOMINMAX
            WIN32_LEAN_AND_MEAN
            UNICODE
            _UNICODE
        )
    endif()
elseif(APPLE)
    target_compile_definitions(wizard_team_app_console PRIVATE
        WIZARD_TEAM_APP_MACOS=1
    )
    if(TARGET wizard_team_app)
        target_compile_definitions(wizard_team_app PRIVATE
            WIZARD_TEAM_APP_MACOS=1
        )
    endif()
endif()

target_link_libraries(wizard_team_app_console PRIVATE
    nlohmann_json::nlohmann_json
)

if(WIN32 OR APPLE)
    if(TARGET wizard_team_app)
        target_link_libraries(wizard_team_app PRIVATE
            nlohmann_json::nlohmann_json
        )
    endif()
endif()

if(WIN32)
    target_link_libraries(wizard_team_app_console PRIVATE
        comctl32
        shell32
        uxtheme
        shlwapi
        rpcrt4
    )
    if(TARGET wizard_team_app)
        target_link_libraries(wizard_team_app PRIVATE
            comctl32
            shell32
            uxtheme
            shlwapi
            rpcrt4
        )
    endif()
elseif(APPLE)
    find_library(APPKIT_FRAMEWORK AppKit REQUIRED)
    find_library(COCOA_FRAMEWORK Cocoa REQUIRED)
    find_library(UNIFORM_TYPE_IDENTIFIERS_FRAMEWORK UniformTypeIdentifiers REQUIRED)
    if(TARGET wizard_team_app)
        target_link_libraries(wizard_team_app PRIVATE
            ${APPKIT_FRAMEWORK}
            ${COCOA_FRAMEWORK}
            ${UNIFORM_TYPE_IDENTIFIERS_FRAMEWORK}
        )
    endif()
endif()
