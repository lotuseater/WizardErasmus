# MemPalace Assessment After Pull

Date: 2026-04-26

## Scope

Assess the current `C:\Users\Oleh\Documents\GitHub\mempalace` repo after pulling latest `main`, decide how useful it is now, identify ideas worth borrowing into WizardErasmus and/or Cognos, and decide whether to keep its machine-level hooks enabled.

## Sources Inspected

- `mempalace` pulled from `origin/main` to `94f1689` / tag `v3.3.3`.
- `README.md`, `CHANGELOG.md`, `pyproject.toml`, `benchmarks/BENCHMARKS.md`.
- `docs/rfcs/002-source-adapter-plugin-spec.md`, `docs/schema.sql`, `docs/CLOSETS.md`, `docs/HISTORY.md`.
- Code: `mempalace/mcp_server.py`, `searcher.py`, `project_scanner.py`, `knowledge_graph.py`, `hooks/*.sh`.
- WizardErasmus memory/search code: `src/mcp/wizard_db.py`, `src/mcp/wizard_mcp_server.py`.
- Cognos memory/search/orchestration code: `Cognos/src/memory/knowledge_base.h`, `knowledge_base.cpp`, `ontology_projection.h`, `ontology_projection.cpp`, `src/corpus/corpus_store.h`, `src/training/memory_consolidator.h`, `src/training/trainer.cpp`, `src/orchestration/evidence_fusion.h`, `src/orchestration/evidence_fusion.cpp`, `src/core/probability.h`.

## Verified State

- Pull succeeded: `main...origin/main` at `94f1689 (tag: v3.3.3)`.
- The pull initially conflicted with local hook edits. The hook conflict was resolved in favor of upstream's newer design, keeping only a local `TRIGGER` parse in `hooks/mempal_precompact_hook.sh`.
- Active global Claude mempalace hook was disabled in `C:\Users\Oleh\.claude\settings.json`. Backup: `C:\Users\Oleh\.claude\backups\settings.disable-mempalace-hook-20260426-185026.json`.
- The mempalace repo itself was kept. Core code was not removed.

## Verification Results

- `PYTHONUTF8=1 py -3.14 -m mempalace --help` works and exposes `init`, `mine`, `sweep`, `search`, `compress`, `wake-up`, `split`, `hook`, `instructions`, `repair`, `mcp`, `migrate`, and `status`.
- Plain `py -3.14 -m mempalace --help` fails on this Windows console with `UnicodeEncodeError` for a Unicode arrow. This is a live Windows usability bug.
- Focused tests:
  - `tests/test_cli.py`, `tests/test_hooks_shell.py`, `tests/test_hooks_cli.py`, `tests/test_searcher.py` produced `146 passed, 3 skipped, 1 failed, 3 errors`.
  - Failures/errors were in Chroma/ONNX search setup and one missing `results` shape after search error. This makes search reliability too weak for automatic hook use here.
- Shell syntax checks for `hooks/mempal_save_hook.sh` and `hooks/mempal_precompact_hook.sh` pass under WSL bash.

## Usefulness Estimate

Current usefulness: medium as a research/code source, low-to-medium as a live global hook.

The repo is more serious than before: it has pluggable backend scaffolding, source-adapter RFCs, a large MCP surface, hook hardening, Windows fixes, Chroma lifecycle work, entity detection, a temporal KG, and benchmark discipline. The core idea is valuable: keep verbatim raw memory as the source of truth, add compact index layers, and use retrieval/ranking rather than LLM summarization as the default memory path.

It is not ready to run automatically in this machine's global hooks. The active hook layer already caused operational friction, Windows help still crashes without UTF-8, and search tests can fail due Chroma/ONNX model handling. Keeping it callable manually is fine; keeping it as a Stop hook is not.

## Ideas Worth Borrowing

1. **Verbatim drawer plus compact index layer**

Borrow into WizardErasmus memory as a distinction between raw evidence and compact routing records. Wizard already has `structured_memory`, FTS5, embeddings, and graph edges. The missing discipline is a clear rule that raw excerpts remain first-class evidence while summaries/index cards only route to them.

2. **Source adapter contract**

Borrow the RFC 002 shape into WizardErasmus importers: source identity, version token, declared transformations, privacy class, metadata schema, and incremental ingest. This is useful for Codex/Claude transcripts, Git history, docs, issue trackers, and Cognos corpora.

3. **Declared transformations**

Use in both WizardErasmus and Cognos. Imported material should record whether it is byte-preserved, cleaned, summarized, chunked, or tool-chrome-stripped. This would prevent mixing raw evidence with lossy notes.

4. **Query-time dedup over ingest-time deletion**

MemPalace deliberately keeps duplicate source records and dedups at query/ranking time. WizardErasmus should adopt this for conversation imports because the same fact may appear in a transcript, a commit, and a research note with different evidential value.

5. **Temporal KG validity windows**

MemPalace's KG schema is simpler than Cognos, but the explicit `valid_from` / `valid_to` pattern is worth keeping visible in Wizard tools. Cognos already has richer salience/trust/truth-status machinery; Wizard should borrow validity windows without adopting a separate KG store.

6. **Cognos scoring remains stronger**

Cognos has a more mature retrieval score breakdown: lexical, dense, recency, source trust, graph proximity, focus coverage, neighbor support, usage, confidence, visual, phrase, and forgetting penalty. Borrow from Cognos into WizardErasmus first; use MemPalace mainly for ingest/source contracts and raw-memory discipline.

## Cognos Ideas To Borrow Into WizardErasmus

Cognos is currently the better source for memory quality, retrieval explainability, confidence handling, and grounded-answer discipline. WizardErasmus already has the right substrate: `structured_memory`, `memory_edges`, `schema_memories`, `production_patterns`, FTS5, optional `sqlite-vec`, decay fields, and graph traversal. The useful work is mostly a port of Cognos' ranking and evidence model onto Wizard's Python/SQLite implementation, not a replacement of Wizard's store.

1. **Explainable retrieval score breakdown**

Borrow Cognos' `RetrievalScoreBreakdown` style into Wizard recall results. Wizard currently ranks through RRF, vector/FTS/focus/confidence/freshness/use-count signals, but the returned score is not decomposed enough to audit why a memory won. Add a per-result `score_breakdown` and `reason` field with lexical, dense, FTS/phrase, focus coverage, recency/freshness, confidence, usage, graph proximity, neighbor support, source trust, visual, and forgetting penalty. This would make memory failures debuggable from tool output instead of requiring database inspection.

2. **Source trust, truth status, and ontological role as first-class fields**

Cognos' `MemoryNode` carries `source_trust`, `salience`, `truth_status`, `supersedes_id`, and `ontological_role` alongside normal memory content. Wizard should add or normalize equivalent fields on `structured_memory`. The immediate value is cleaner ranking: verified repo facts, generated summaries, chat transcripts, and stale assumptions should not rank as if they have the same evidential status.

3. **Raw corpus store separated from distilled memory**

Cognos separates `CorpusDocument` / `CorpusChunk` raw evidence from consolidated graph memories. This matches the MemPalace "verbatim drawer plus index layer" idea, but Cognos shows how to connect it to native retrieval. Wizard should add a `raw_evidence` or `corpus_chunks` table for transcripts, docs, git history, screenshots/OCR, and external project notes, then keep `structured_memory` as distilled routeable facts/procedures. This avoids losing original evidence while still keeping recall compact.

4. **Corpus audit before ingest or training**

Cognos runs a corpus audit before `native-memory-train` and blocks on coverage/truth issues. Wizard importers should copy that discipline: report missing source ids, placeholder content, duplicate-only sources, non-searchable chunks, broken provenance, and lossy transformations before promoting imports into durable memory. This is more useful than silently importing large conversation/history dumps.

5. **Consolidator from raw evidence into semantic, procedural, relation, and schema memories**

Cognos' `MemoryConsolidator` reports semantic memories, procedural memories, working memories, relation memories, relation edges, schema memories, and schema edges. Wizard already has places for these categories, including `production_patterns` and `schema_memories`. A Wizard consolidator should read raw evidence batches and emit: stable repo facts, tool/procedure memories, source-backed graph edges, reusable schema memories, and production-pattern candidates.

6. **Relation schema transfer and analogy tracking**

Cognos tracks relation schemas with role labels, canonical patterns, positive/negative examples, transfer attempts, and transfer successes. Wizard has `schema_memories`, but should borrow the outcome tracking. This would help Wizard distinguish "this relation pattern usually works" from "this is just one graph edge", especially for recurring project structures like hook -> runner -> child script, source adapter -> transform -> evidence chunk, or GUI harness -> window -> automation action.

7. **Graph-aware neighbor support and relation-chain retrieval**

Cognos boosts candidates when nearby graph neighbors cover the query focus and can search relation chains such as causal, procedural, part-of, enables, depends-on, and explains. Wizard has `memory_edges` and traversal, so the borrow is practical: after initial vector/FTS candidates, refine the top candidate set by checking 1-2 hop neighbors for query-token support and relation compatibility.

8. **Salience-aware decay with explicit forgetting penalty**

Wizard already has decay fields and `last_decayed_at`, but Cognos' ranking makes decay visible as a `forgetting_penalty` and protects salient memories with a salience floor. Borrow the explicit penalty into retrieval scoring, not only background maintenance. That gives stale memories a clear ranking cost while allowing critical durable facts to stay findable.

9. **Evidence fusion for answer/readiness decisions**

Cognos' `EvidenceFusionEngine` fuses readings into `grounded_answer`, `needs_replan`, `stop_or_abstain`, and `command_help_certainty` estimates with uncertainty and a rationale trace. Wizard could use a Python version as a gate before tools produce strong answers from memory: fuse memory score, source trust, corpus support, graph agreement, contradiction flags, and command availability into "answer now", "ask/replan", or "abstain".

10. **Jaynesian confidence and support/contradiction IDs**

Cognos' `BeliefEngine` stores support and contradiction evidence IDs and updates confidence in dB space. Wizard does not need the full math everywhere, but the support/contradiction record is worth porting for durable facts. A memory should be able to say which raw chunks support it, which chunks contradict it, and whether its confidence was reinforced by independent evidence or only repeated in the same source.

11. **Ontology projection as derived views, not stored truth**

Cognos' `ontology_projection` derives hierarchies, fact-forming nodes, and relation-schema candidates from graph edges without mutating the source KB. Wizard should use the same rule for dashboards and OLAP-style summaries: derive project hierarchies, dependency trees, and evidence dimensions from `memory_edges` and memory roles, but keep those projections rebuildable and non-authoritative.

12. **Strict grounding evidence packs**

Cognos' `trainer.cpp` builds a combined evidence block from graph evidence and corpus evidence, then instructs the model to answer only from supplied evidence and mention uncertainty if weak. Wizard should borrow this for memory-backed responses: every high-confidence answer from memory should be traceable to a compact evidence pack with raw chunks plus distilled memories.

13. **Visual memory path for DAB and screenshots**

Cognos includes visual memory hooks and visual scoring. WizardErasmus has DAB as a first-class live GUI surface, so the useful borrow is to store visual observations as source-backed memory: screenshot/OCR hash, window/app identity, detected controls, task outcome, and linked procedural memory. This would make repeated GUI debugging less dependent on ephemeral screenshots.

## Recommended Cognos-To-Wizard Port Order

1. **P0: retrieval explainability.** Add `score_breakdown` and `reason` output to Wizard recall using the signals already computed in `wizard_db.py`.
2. **P0: provenance fields.** Add or normalize `source_trust`, `salience`, `truth_status`, `supersedes_id`, and `ontological_role` in `structured_memory` migrations.
3. **P1: raw evidence store.** Add `raw_evidence` / `corpus_chunks` tables and link structured memories back to raw excerpts.
4. **P1: corpus audit.** Add an import-audit command before bulk conversation/docs/git imports can promote records into durable memory.
5. **P1: consolidator.** Build a Wizard consolidator that turns raw evidence into semantic memories, procedures, graph edges, schemas, and production-pattern candidates.
6. **P2: graph refinement.** Add neighbor-support scoring and relation-chain search to rerank top recall candidates.
7. **P2: confidence evidence model.** Add support/contradiction evidence IDs and optionally a Jaynesian dB confidence helper.
8. **P2: evidence fusion gate.** Add an answer-readiness fusion trace for memory-backed tools.
9. **P3: visual memory.** Connect DAB screenshot/OCR observations to raw evidence, structured visual memories, and procedural memories.

## Do Not Borrow Yet

- Global Stop-hook auto-save. It is too invasive and has already produced hook failures.
- AAAK as a default compression layer. MemPalace's own history says AAAK is lossy and weaker than raw recall for benchmark retrieval.
- ChromaDB as a required WizardErasmus dependency. Wizard already has SQLite/FTS/sqlite-vec paths that are easier to operate globally.
- A separate mempalace MCP server in the default toolchain. It overlaps with Wizard memory tools and adds another persistence surface.

## Actions Taken

- Pulled mempalace latest from `origin/main`.
- Resolved hook conflicts enough for the repo to be usable.
- Disabled the active Claude mempalace Stop hook.
- Left the mempalace repo and core code intact for future mining and borrowing.
- Hardened Codex native PostToolUse hooks separately with `codex_failopen_hook_runner.py` so advisory hook failures no longer surface as `PostToolUse hook (failed)`.

## Recommended Next Implementation Work

1. Add a WizardErasmus `source_adapters` import contract modeled on MemPalace RFC 002, but backed by existing `wizard_db.py`.
2. Add `raw_evidence` / `index_card` memory roles in WizardErasmus so retrieval can preserve original text while still using compact route hints.
3. Port Cognos scoring signals into Wizard recall before adding any new vector backend.
4. Keep mempalace disabled as an automatic hook until its Windows UTF-8 bug and Chroma/ONNX search-test failures are fixed locally.
