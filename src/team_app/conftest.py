from __future__ import annotations

from pathlib import Path


AGGREGATORS = {
    Path(__file__).with_name("test_team_app.py").resolve(): "test_team_app_",
    Path(__file__).with_name("test_team_app_real_launchers.py").resolve(): "test_team_app_real_launchers_",
    Path(__file__).with_name("test_team_app_restore.py").resolve(): "test_team_app_restore_",
    Path(__file__).with_name("test_team_app_workflows.py").resolve(): "test_team_app_workflows_",
}


def _explicit_paths(config) -> set[Path]:
    paths: set[Path] = set()
    for arg in getattr(config, "args", ()):
        raw = str(arg).split("::", 1)[0]
        if not raw:
            continue
        candidate = Path(raw)
        if candidate.is_file():
            paths.add(candidate.resolve())
    return paths


def pytest_ignore_collect(collection_path, config) -> bool:
    path = Path(str(collection_path)).resolve()
    split_prefix = AGGREGATORS.get(path)
    if split_prefix is None:
        return False
    explicit = _explicit_paths(config)
    if path not in explicit:
        return True
    return any(
        item.parent == path.parent
        and item.name.startswith(split_prefix)
        and item.suffix == ".py"
        for item in explicit
    )


def pytest_collection_modifyitems(config, items) -> None:
    removed = []
    for aggregator, split_prefix in AGGREGATORS.items():
        has_split_items = any(
            Path(str(item.path)).name.startswith(split_prefix)
            and Path(str(item.path)).suffix == ".py"
            and Path(str(item.path)).resolve() != aggregator
            for item in items
        )
        if not has_split_items:
            continue
        removed.extend(
            item
            for item in items
            if Path(str(item.path)).resolve() == aggregator
        )
    if removed:
        removed_ids = {id(item) for item in removed}
        config.hook.pytest_deselected(items=removed)
        items[:] = [item for item in items if id(item) not in removed_ids]
