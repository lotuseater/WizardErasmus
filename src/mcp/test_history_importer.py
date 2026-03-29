import json
from pathlib import Path

import history_importer


def _write_session(path: Path, entries: list[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for role, text in entries:
            json.dump({
                "message": {
                    "role": role,
                    "content": [{"type": "text", "text": text}],
                }
            }, handle)
            handle.write("\n")


def test_scan_history_reads_project_and_subagent_logs(tmp_path: Path):
    project_dir = tmp_path / "wizard-project"
    _write_session(
        project_dir / "root.jsonl",
        [("assistant", "Remember that CMake presets must be used for builds.")],
    )
    _write_session(
        project_dir / "subagent" / "worker.jsonl",
        [("assistant", "Lesson learned: define NOMINMAX before Windows.h on MSVC.")],
    )

    candidates = history_importer._scan_history(project_dir, limit=10)

    titles = [candidate["title"].lower() for candidate in candidates]
    session_files = {Path(candidate["session_file"]).name for candidate in candidates}

    assert len(candidates) == 2
    assert any("cmake presets must be used" in title for title in titles)
    assert any("define nominmax before windows.h" in title for title in titles)
    assert session_files == {"root.jsonl", "worker.jsonl"}
