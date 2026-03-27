# Security Scan — Changed Files

Run documented security checks against recently changed files. Based on the critical C++ bugs catalog and Wizard Erasmus security-first principles.

## Steps

1. **Identify changed files**: Run `git diff --name-only HEAD~1` (or vs main branch if on a feature branch)
2. **For each changed file**, check for these known vulnerability patterns:

### Command Injection (CRITICAL)
- Search for: `system()`, `popen()`, `exec()`, `ShellExecute`, `CreateProcess`, `subprocess.run`, `subprocess.Popen`, `os.system`
- Verify: All user-supplied or external strings are sanitized before shell execution
- Check: Are arguments passed as arrays (safe) or concatenated strings (unsafe)?

### Dangling References
- Search for: raw pointers stored from WebSocket callbacks, `shared_ptr` captures in lambdas, references to temporary objects
- Verify: Captured references outlive their callbacks
- Check: Are WebSocket `on_message` handlers accessing objects that could be destroyed?

### Hardcoded Paths / Secrets
- Search for: `C:\\Users\\`, `C:/Users/`, hardcoded API keys, tokens, passwords, `.env` values inline
- Verify: All paths use configuration or environment variables
- Check: No secrets in committed code

### SQL Injection
- Search for: string concatenation in SQL queries (`f"SELECT...{var}"`, `"SELECT..." + var`)
- Verify: All queries use parameterized statements (`?` placeholders)

### Path Traversal
- Search for: User-controlled paths passed to file operations without sanitization
- Verify: Paths are validated against allowed directories (chroot-like checks)

### Buffer/Bounds Issues (C++ only)
- Search for: raw `new`/`delete`, unchecked array indices, `strcpy`/`sprintf`
- Verify: Using smart pointers, `std::string`, bounds-checked containers

3. **Report findings** with severity (CRITICAL/HIGH/MEDIUM/LOW), file:line, and suggested fix
4. **If no issues found**, confirm clean scan with list of files checked
