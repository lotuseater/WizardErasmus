# DAB Health Check — Verify Desktop Automation

Screenshot and OCR verification that the Desktop Automation Bridge is working correctly and that automated actions succeeded.

## Steps

1. **Check DAB availability**: Use `dab_list_windows` to verify the bridge is responding
   - If it fails: Report "DAB bridge is not running" and suggest starting it

2. **Window discovery**: List all visible windows and report:
   - Total window count
   - Key applications detected (VS Code, terminals, browsers)
   - Any windows with "(Not Responding)" in title

3. **Screenshot test**: Take a screenshot of the primary monitor using `dab_screenshot`
   - Verify the screenshot is non-empty and reasonable dimensions
   - Report resolution and DPI scaling detected

4. **OCR verification**: Run `dab_ocr` on the screenshot
   - Verify text is being extracted
   - Report sample of recognized text (first 200 chars)
   - Flag if OCR returns empty (possible DPI/rendering issue)

5. **VS Code check** (if running):
   - Use `dab_find_window` to locate VS Code
   - Report which project is open (from title bar)
   - Verify accessibility tree is available via `dab_tree`

6. **Input test** (optional, only if user confirms):
   - Test mouse position reporting via `dab_get_cursor`
   - Report current cursor coordinates

7. **Health summary**:
   - DAB Bridge: OK/FAIL
   - Window Discovery: OK/FAIL (count)
   - Screenshot: OK/FAIL (resolution)
   - OCR: OK/FAIL (confidence)
   - VS Code: OK/FAIL/NOT RUNNING
   - Overall: HEALTHY / DEGRADED / OFFLINE

## Notes
- Multi-monitor: Check all monitors if available
- DPI: Report if scaling != 100% (known to cause coordinate offset issues)
- Never send input to VS Code windows where Claude Code is running (safety rule)
