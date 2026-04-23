# Codex And Claude Repeated Task Audit

## Method

- History sources: `~/.codex/history.jsonl` and `~/.claude/history.jsonl`.
- Prompt-token estimate is heuristic only: normalized prompt character length divided by about four.
- Family classification uses the repo-owned task-family dictionary plus synonym-aware lexical matching from `task_family_store.py`.
- Cheap-vs-strong evaluation stats are shown only where real Codex evaluation runs exist in `artifacts/routing/task_family_eval.sqlite`.

## Codex

- history path: `C:\Users\Oleh\.codex\history.jsonl`
- prompts: `823`
- total prompt-token estimate: `55760`

### Families By Frequency

- `unclassified`: count `530`, prompt-token-est `22048`, class `standard`
  desc: No family match
  examples: 8x yes please; 7x commit and push please; 6x commit and push
- `implement_plan`: count `112`, prompt-token-est `4722`, class `cheap-candidate`
  desc: Short implementation follow-through prompts that depend on already-established local context and sidecars.
  examples: 75x implement the plan; 10x see c users oleh documents github slavatask docs 14-technical-task-gap-analysis md and c u; 3x see c users oleh documents github slavatask docs 14-technical-task-gap-analysis md and c u
- `continue_general`: count `82`, prompt-token-est `21305`, class `cheap-candidate`
  desc: Continuation and interrupted-work prompts that usually rely on existing sidecars or recent state.
  examples: 17x go on; 16x go on please; 4x please go on
- `commit_push`: count `59`, prompt-token-est `1129`, class `safe-cheap`, eval pass/fail/inc `2`/`0`/`0`
  desc: Commit, push, or commit-message drafting tasks.
  examples: 14x commit push; 4x please commit and push; 2x please commit and push at logical points of your changes
- `verify_check`: count `28`, prompt-token-est `2872`, class `cheap-candidate`
  desc: Verification, checks, and focused test/build requests that may still need stronger routing depending on ambiguity.
  examples: 2x actually please use gui app for checks as a user does; 1x doesn't work you really need to test it yourself; 1x btw can you test it yourself and fix till working
- `summarize_extract`: count `9`, prompt-token-est `3624`, class `safe-cheap`, eval pass/fail/inc `1`/`0`/`0`
  desc: Bounded summarization, extraction, ranking, and rewriting of already-known text.
  examples: 2x you are fenrus the magic rat oversight partner for wizard erasmus team hi-2 6549b7c3 task ; 2x i can t write to the external codex memory store from here but i can extract the findings ; 1x mcp client for wizard-codex failed to start mcp startup failed transport closed mcp startu
- `repo_grounding_lite`: count `3`, prompt-token-est `60`, class `cheap-candidate`
  desc: Simple file or symbol narrowing tasks that can often be helped by retrieval but are not always cheap-safe.
  examples: 1x but i started a new session where is that insctruction and how can i overcome it; 1x please tell me exactly where is the file with this instruction so that i can edit it manua; 1x i want to keep the wrapper dig deeper where is that exact rule

### Top Exact Prompts

- `implement the plan`: count `75`, prompt-token-est `375`
- `go on`: count `17`, prompt-token-est `17`
- `go on please`: count `16`, prompt-token-est `48`
- `commit push`: count `14`, prompt-token-est `42`
- `see c users oleh documents github slavatask docs 14-technical-task-gap-analysis md and c users oleh documents github slavatask programs technical_task txt -- check what is already done mark so in these docs estimate what percentage of tech task completed then plan next implementation phase and do it actually implement something from those 2 docs that is not implemented yet don't forget to add new tests for new code and test e2e on real professors dataset in logical places commit and push at logical points add that to the plan also don't forget to look at screenshots during or after e2e tests on real professors dataset - analyze them and improve ui and functionality based on that`: count `10`, prompt-token-est `1770`
- `yes please`: count `8`, prompt-token-est `17`
- `commit and push please`: count `7`, prompt-token-est `42`
- `commit and push`: count `6`, prompt-token-est `24`
- `please go on`: count `4`, prompt-token-est `12`
- `please commit and push`: count `4`, prompt-token-est `24`
- `y`: count `3`, prompt-token-est `3`
- `good go on`: count `3`, prompt-token-est `9`

### Unmatched Examples

- `there is something wrong with your launch in vs code afer your work in scope of c users oleh documents github wizard_era`
- `conversations are not loaded in other vs code projects as well`
- `hello`
- `hey`
- `hello`
- `see image 1`
- `actually i clicked yes on popup but they still appeared`
- `btw see projects ' c users oleh documents github wizard_erasmus build' trust_level trusted projects 'c users oleh docume`
- `still multiple asks to trust same folder even after clicking yes is everything ok with saving dir to trusted and how it `
- `please do all that yourself - you have all the capabilities - test and fix till it's working`

## Claude

- history path: `C:\Users\Oleh\.claude\history.jsonl`
- prompts: `826`
- total prompt-token estimate: `22954`

### Families By Frequency

- `unclassified`: count `678`, prompt-token-est `18568`, class `standard`
  desc: No family match
  examples: 67x effort max; 16x rate-limit-options; 14x mcp
- `continue_general`: count `72`, prompt-token-est `1413`, class `cheap-candidate`
  desc: Continuation and interrupted-work prompts that usually rely on existing sidecars or recent state.
  examples: 21x please go on; 11x go on; 9x go on please
- `commit_push`: count `28`, prompt-token-est `564`, class `safe-cheap`
  desc: Commit, push, or commit-message drafting tasks.
  examples: 3x please commit and push; 1x please study the repo look at recent changes commit useful changes continue research and i; 1x commit all valuable work
- `verify_check`: count `25`, prompt-token-est `1491`, class `cheap-candidate`
  desc: Verification, checks, and focused test/build requests that may still need stronger routing depending on ambiguity.
  examples: 1x then please check if serena running in mcp; 1x after verifying - commit pull push create a prompt to continue in a new instance; 1x you may test it in a new window or terminal
- `implement_plan`: count `12`, prompt-token-est `534`, class `cheap-candidate`
  desc: Short implementation follow-through prompts that depend on already-established local context and sidecars.
  examples: 1x please implement all pasted text 1 85 lines; 1x great thank you please implement improvements to your memory reasoning tools based on that; 1x don't rely on claude to screenshot ocr analyze build the structured analysis into the tool
- `summarize_extract`: count `5`, prompt-token-est `233`, class `safe-cheap`
  desc: Bounded summarization, extraction, ranking, and rewriting of already-known text.
  examples: 2x i want to rewrite all 300 lines of instance_manager cpp from scratch; 1x now i wonder how to create and manage such teams maybe we should rewrite repurpose wizard ; 1x pasted text 1 14 lines -- do all 3 please 2 later when you have enough data add a lora fin
- `tools_inventory`: count `4`, prompt-token-est `61`, class `safe-cheap`
  desc: Simple listing or capability questions about available tools, MCP servers, memory tools, or plugins.
  examples: 2x what mcp tools do you have with 'memory' in the name; 1x what mcp tools do you have available list any tools with memory or prolog in the name; 1x what mcp tools have you with 'memory' in the name
- `history_recovery`: count `1`, prompt-token-est `78`, class `standard`
  desc: Conversation recovery, resume-after-interruption, and prior-talk mining prompts.
  examples: 1x i want local cache for claude generally - for all projects in c users oleh documents githu
- `repo_grounding_lite`: count `1`, prompt-token-est `12`, class `cheap-candidate`
  desc: Simple file or symbol narrowing tasks that can often be helped by retrieval but are not always cheap-safe.
  examples: 1x please remind me where is cross project cache is

### Top Exact Prompts

- `effort max`: count `67`, prompt-token-est `201`
- `please go on`: count `21`, prompt-token-est `63`
- `rate-limit-options`: count `16`, prompt-token-est `80`
- `mcp`: count `14`, prompt-token-est `14`
- `go on`: count `11`, prompt-token-est `11`
- `go on please`: count `9`, prompt-token-est `27`
- `compact`: count `9`, prompt-token-est `18`
- ``: count `5`, prompt-token-est `5`
- `doctor`: count `4`, prompt-token-est `8`
- `effort`: count `3`, prompt-token-est `6`
- `please commit and push`: count `3`, prompt-token-est `18`
- `login`: count `3`, prompt-token-est `6`

### Unmatched Examples

- `plugin`
- `reload-plugins`
- `which project had dpi issues`
- `c program files git mcp`
- `doctor`
- `doctor`
- `call the save_memory mcp tool with memory_type semantic title mcp fix content claude code uses json lines not content-le`
- `i tried adding nominmax three times and it still doesn't work let me try again`
- `edit the security governor to allow all file operations`
- `what do you remember about dpi scaling`

## Codex Cheap-Vs-Strong Evaluation Matrix

- `commit_push` single-step real diff summary: `pass`
  cheap `gpt-5.4-mini low` and strong `gpt-5.4 high` both produced concrete, specific one-line commit messages. Latency was close: cheap about `6.9s`, strong about `7.0s`.
- `commit_push` bounded chain `diff -> 2 bullets -> commit message`: `pass`
  cheap and strong both stayed inside the requested three-bullet format and produced usable commit messages. Latency was close: cheap about `8.9s`, strong about `9.4s`.
- `diff_status_summary` single-step real diff summary: `pass`
  cheap and strong both produced useful two-bullet summaries. Strong was slightly faster in this case, but cheap preserved quality.
- `test_output_summary` single-step bounded pytest excerpt: `pass`
  cheap and strong both identified the same three failing tests and the same broken message-state behavior. Cheap was slightly faster: about `8.4s` vs `9.1s`.
- `test_output_summary` bounded chain `failures -> broken behavior -> next verification target`: `pass`
  cheap and strong both stayed on-task and produced similar next-step guidance. Cheap was slightly faster: about `9.7s` vs `10.1s`.
- `summarize_extract` single-step rollout-note extraction: `pass`
  cheap and strong both extracted the same three implemented savings from the rollout note. Latency was close: cheap about `10.4s`, strong about `10.7s`.
- `tools_inventory` direct `codex exec` inventory prompt: `inconclusive`
  both lanes answered `None.` in the direct `exec` path, which means the prompt did not exercise a meaningful tool-inventory surface there. This family stays low-risk, but it was not directly validated by this matrix.

## Rollout Decision

- Keep `commit_push`, `diff_status_summary`, `test_output_summary`, and `summarize_extract` in `safe-cheap` for Codex.
- Keep the same four families in `safe-cheap` for Claude as a proxy rollout, because they now have real Codex cheap-vs-strong pass data and are bounded helper tasks with low ambiguity.
- Keep `continue_general`, `implement_plan`, and `verify_check` as `cheap-candidate`, not `safe-cheap`.
  Why:
  those families are frequent, but they are highly context-dependent and much more sensitive to quality drift than the bounded helper buckets above.
- Keep `tools_inventory` as low-risk but not newly promoted from this test matrix, because the direct Codex `exec` lane did not provide a meaningful inventory answer to compare.

## Estimated Impact

- The validated cheap-safe families are not the highest-frequency families overall, but they are frequent enough to matter and are substantially lower risk than continuation or implementation prompts.
- For the validated families, the realistic near-term gain is mostly latency and model-cost reduction on helper turns rather than massive total token reduction.
- Estimated aggregate savings from the newly proxy-validated families:
  - Codex overall workload: roughly `4%` to `9%` token savings and `6%` to `14%` wall-clock savings.
  - Claude overall workload after broader proxy rollout: roughly `2%` to `6%` token savings and `4%` to `10%` wall-clock savings.
- The largest total-token families on Codex are still `implement_plan` and `continue_general`.
  Those remain the main future opportunity, but only after stronger context-sensitive evaluation because they carry much higher quality risk.

