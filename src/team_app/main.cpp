#include <windows.h>
#include <shellapi.h>
#include "app_window.h"

int WINAPI wWinMain(HINSTANCE hInstance, HINSTANCE, LPWSTR, int nCmdShow) {
    AppWindow app;
    int argc = 0;
    LPWSTR* argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (argv) {
        for (int i = 1; i < argc; ++i) {
            std::wstring arg = argv[i] ? argv[i] : L"";
            if (arg == L"--restore-run" && i + 1 < argc) {
                app.setRestoreRequestPath(argv[++i]);
            }
        }
        LocalFree(argv);
    }
    return app.run(hInstance, nCmdShow);
}
