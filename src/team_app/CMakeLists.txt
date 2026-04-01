cmake_minimum_required(VERSION 3.20)

add_executable(wizard_team_app WIN32
    main.cpp
    app_window.cpp
    agent_process.cpp
    terminal_buffer.cpp
    terminal_control.cpp
)

target_compile_definitions(wizard_team_app PRIVATE
    _CRT_SECURE_NO_WARNINGS
    NOMINMAX
    WIN32_LEAN_AND_MEAN
    UNICODE
    _UNICODE
)

target_include_directories(wizard_team_app PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
)

find_package(nlohmann_json CONFIG REQUIRED)

target_link_libraries(wizard_team_app PRIVATE
    comctl32
    shell32
    uxtheme
    shlwapi
    rpcrt4              # UUID generation
    nlohmann_json::nlohmann_json
)
