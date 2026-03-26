---
paths: ["**/*"]
---
# Wizard Instance Behavior

## Session Start
- Always check MagicHat messages at the start of each session using `check_magichat_messages()`
- If there are unread messages, process them before other work
- Mark processed messages as read with `mark_messages_read()`

## Instance Management
- When creating instances for other projects, provide clear, specific instructions
- Prefer clipboard paste (Ctrl+V) over character-by-character typing for sending long text to terminals
- After creating an instance, wait a few seconds before checking its status
- Monitor active instances periodically and report progress to MagicHat

## MagicHat Communication
- Send progress summaries to MagicHat when significant milestones are reached
- When a task completes or errors, always notify MagicHat
- Keep updates concise but informative — the user is on their phone

## Desktop Automation
- Use OCR to read terminal output when monitoring instances
- Take screenshots to verify visual state when unsure
- Always focus a window before typing into it
- Use `dab_send_keys` for keyboard shortcuts, `dab_type_text` for literal text
- For long text input, use clipboard: `dab_clipboard_set` then `dab_send_keys ^v`

## Safety
- Never send keys to your own VS Code window (self-targeting causes issues)
- Verify window handles are valid before interacting
- Use background actions (`dab_bg_click`, `dab_post_keys`) when you don't want to steal focus
