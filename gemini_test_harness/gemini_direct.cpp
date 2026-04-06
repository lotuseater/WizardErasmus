
#include <windows.h>
#include <iostream>
#include <string>
#include <vector>
#include <filesystem>
#include <fstream>

std::wstring resolvePath(const std::wstring& name) {
    wchar_t path[MAX_PATH];
    DWORD len = SearchPathW(nullptr, name.c_str(), nullptr, MAX_PATH, path, nullptr);
    if (len == 0) return L"";
    return std::wstring(path);
}

std::wstring resolveGeminiJsPath() {
    wchar_t path[MAX_PATH];
    DWORD len = SearchPathW(nullptr, L"gemini.cmd", nullptr, MAX_PATH, path, nullptr);
    if (len == 0) return L"";

    std::filesystem::path cmdPath(path);
    std::filesystem::path jsPath = cmdPath.parent_path() / L"node_modules" / L"@google" / L"gemini-cli" / L"bundle" / L"gemini.js";
    
    if (std::filesystem::exists(jsPath)) {
        return jsPath.wstring();
    }
    return L"";
}

int main() {
    SetConsoleOutputCP(CP_UTF8);
    std::wcout << L"--- Gemini Direct Prototype ---" << std::endl;
    
    std::wstring nodePath = resolvePath(L"node.exe");
    std::wstring jsPath = resolveGeminiJsPath();

    if (nodePath.empty()) {
        std::cerr << "ERROR: node.exe not found in PATH" << std::endl;
        return 1;
    }
    if (jsPath.empty()) {
        std::cerr << "ERROR: gemini.js not found" << std::endl;
        return 1;
    }

    std::wcout << L"DEBUG: nodePath=" << nodePath << std::endl;
    std::wcout << L"DEBUG: jsPath=" << jsPath << std::endl;

    while (true) {
        std::cout << "READY_FOR_INPUT" << std::endl;
        std::string input;
        if (!std::getline(std::cin, input) || input == "EXIT") break;
        if (input.empty()) continue;

        SECURITY_ATTRIBUTES sa = { sizeof(sa), nullptr, TRUE };
        HANDLE hInR, hInW, hOutR, hOutW;

        CreatePipe(&hInR, &hInW, &sa, 0);
        SetHandleInformation(hInW, HANDLE_FLAG_INHERIT, 0);
        CreatePipe(&hOutR, &hOutW, &sa, 0);
        SetHandleInformation(hOutR, HANDLE_FLAG_INHERIT, 0);

        STARTUPINFOW si = { sizeof(si) };
        si.dwFlags = STARTF_USESTDHANDLES;
        si.hStdInput = hInR;
        si.hStdOutput = hOutW;
        si.hStdError = hOutW;

        PROCESS_INFORMATION pi = { 0 };
        std::wstring cmdLine = L"\"" + nodePath + L"\" \"" + jsPath + L"\" -p - --output-format json --approval-mode plan --model flash";

        if (CreateProcessW(nullptr, cmdLine.data(), nullptr, nullptr, TRUE, CREATE_NO_WINDOW, nullptr, nullptr, &si, &pi)) {
            DWORD written;
            WriteFile(hInW, input.c_str(), (DWORD)input.size(), &written, nullptr);
            CloseHandle(hInW);

            std::cout << "GEMINI_START" << std::endl;
            char buffer[4096];
            DWORD bytesRead;
            std::string rawJson;
            while (ReadFile(hOutR, buffer, sizeof(buffer) - 1, &bytesRead, nullptr) && bytesRead > 0) {
                buffer[bytesRead] = '\0';
                rawJson += buffer;
            }

            size_t pos = rawJson.find("\"response\": \"");
            if (pos != std::string::npos) {
                size_t start = pos + 13;
                size_t end = rawJson.find("\"", start);
                while (end != std::string::npos && rawJson[end-1] == '\\') {
                    end = rawJson.find("\"", end + 1);
                }
                std::cout << "RESPONSE: " << rawJson.substr(start, end - start) << std::endl;
            } else {
                std::cout << "RAW_JSON: " << rawJson << std::endl;
            }
            std::cout << "GEMINI_END" << std::endl;

            WaitForSingleObject(pi.hProcess, INFINITE);
            CloseHandle(pi.hProcess);
            CloseHandle(pi.hThread);
        } else {
            std::cerr << "CreateProcessW failed: " << GetLastError() << std::endl;
        }
        CloseHandle(hInR);
        CloseHandle(hOutR);
        CloseHandle(hOutW);
    }
    return 0;
}
