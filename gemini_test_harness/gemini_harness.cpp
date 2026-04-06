#include <windows.h>
#include <iostream>
#include <string>
#include <vector>

void printError(const std::string& msg) {
    DWORD err = GetLastError();
    std::cerr << "[ERROR] " << msg << " (Code: " << err << ")" << std::endl;
}

int main(int argc, char* argv[]) {
    if (argc < 2) {
        std::cerr << "Error: Neither --direct nor --gui was provided." << std::endl;
        return 1;
    }

    std::string firstArg = argv[1];

    if (firstArg == "--version") {
        std::cout << "1.0.0" << std::endl;
        return 0;
    }

    bool isDirect = (firstArg == "--direct");
    bool isGui = (firstArg == "--gui");

    if (!isDirect && !isGui) {
        std::cerr << "Error: Neither --direct nor --gui was provided." << std::endl;
        return 1;
    }

    std::string exeName = isDirect ? "gemini_direct.exe" : "gemini_gui.exe";
    
    // Construct command line for child
    // Windows CreateProcess needs the exe name as part of the command line if we want it to be argv[0]
    std::string cmdLine = exeName;
    for (int i = 2; i < argc; ++i) {
        cmdLine += " \"";
        cmdLine += argv[i];
        cmdLine += "\"";
    }

    STARTUPINFOA si = { sizeof(si) };
    PROCESS_INFORMATION pi = { 0 };

    // Create the process
    if (!CreateProcessA(
            nullptr, 
            const_cast<char*>(cmdLine.c_str()), 
            nullptr, 
            nullptr, 
            TRUE, 
            0, 
            nullptr, 
            nullptr, 
            &si, 
            &pi)) 
    {
        printError("Failed to start " + exeName);
        return 1;
    }

    // Wait for the child process to exit
    WaitForSingleObject(pi.hProcess, INFINITE);

    DWORD exitCode = 0;
    if (!GetExitCodeProcess(pi.hProcess, &exitCode)) {
        printError("Failed to get exit code");
        exitCode = 1;
    }

    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);

    return (int)exitCode;
}
