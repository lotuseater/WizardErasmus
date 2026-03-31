#include <windows.h>
#include "app_window.h"

int WINAPI wWinMain(HINSTANCE hInstance, HINSTANCE, LPWSTR, int nCmdShow) {
    AppWindow app;
    return app.run(hInstance, nCmdShow);
}
