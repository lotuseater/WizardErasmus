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

set(team_app_shared_sources
    launch_profile_utils.cpp
    platform_utils.cpp
    team_shell_presentation.cpp
    team_prompt_builder.cpp
    team_shell_preview.cpp
    team_workflow_controller.cpp
)

set(team_app_windows_sources
    main.cpp
    app_window.cpp
    app_window_layout.cpp
    app_window_rendering.cpp
    app_window_followup.cpp
    document_model.cpp
    document_view.cpp
    agent_process.cpp
    automation_controller.cpp
    environment_service.cpp
    runtime_host_win.cpp
    session_restore_service.cpp
    terminal_buffer.cpp
    terminal_control.cpp
)

set(team_app_macos_sources
    automation_controller.cpp
    environment_service.cpp
    session_restore_service.cpp
    terminal_buffer.cpp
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

if(WIN32 OR APPLE)
    find_package(nlohmann_json CONFIG REQUIRED)
endif()

if(WIN32)

    add_executable(wizard_team_app WIN32
        ${team_app_shared_sources}
        ${team_app_windows_sources}
    )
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
        ${team_app_shared_sources}
        ${team_app_macos_sources}
        ${team_app_macos_support_files}
    )
    set_target_properties(wizard_team_app PROPERTIES
        OUTPUT_NAME "wizard_team_app"
        MACOSX_BUNDLE_BUNDLE_NAME "Wizard Team App"
        MACOSX_BUNDLE_GUI_IDENTIFIER "com.wizarderasmus.teamapp"
        MACOSX_BUNDLE_INFO_PLIST "${CMAKE_CURRENT_SOURCE_DIR}/../team_app_mac/Info.plist.in"
    )
else()
    message(FATAL_ERROR "wizard_team_app is only supported on Windows and macOS")
endif()

target_include_directories(wizard_team_app PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
)

if(APPLE)
    target_include_directories(wizard_team_app PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/../team_app_mac
    )
endif()

target_compile_features(wizard_team_app PRIVATE cxx_std_23)

if(MSVC)
    target_compile_options(wizard_team_app PRIVATE /bigobj)
endif()

if(WIN32)
    target_compile_definitions(wizard_team_app PRIVATE
        _CRT_SECURE_NO_WARNINGS
        NOMINMAX
        WIN32_LEAN_AND_MEAN
        UNICODE
        _UNICODE
    )
elseif(APPLE)
    target_compile_definitions(wizard_team_app PRIVATE
        WIZARD_TEAM_APP_MACOS=1
    )
endif()

if(WIN32 OR APPLE)
    target_link_libraries(wizard_team_app PRIVATE
        nlohmann_json::nlohmann_json
    )
endif()

if(WIN32)
    target_link_libraries(wizard_team_app PRIVATE
        comctl32
        shell32
        uxtheme
        shlwapi
        rpcrt4
    )
elseif(APPLE)
    find_library(APPKIT_FRAMEWORK AppKit REQUIRED)
    find_library(COCOA_FRAMEWORK Cocoa REQUIRED)
    find_library(UNIFORM_TYPE_IDENTIFIERS_FRAMEWORK UniformTypeIdentifiers REQUIRED)
    target_link_libraries(wizard_team_app PRIVATE
        ${APPKIT_FRAMEWORK}
        ${COCOA_FRAMEWORK}
        ${UNIFORM_TYPE_IDENTIFIERS_FRAMEWORK}
    )
endif()
