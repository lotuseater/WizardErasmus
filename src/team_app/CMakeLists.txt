cmake_minimum_required(VERSION 3.20)

add_executable(wizard_team_app WIN32
    main.cpp
    app_window.cpp
    agent_process.cpp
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

target_link_libraries(wizard_team_app PRIVATE
    comctl32
    uxtheme
    shlwapi
)
