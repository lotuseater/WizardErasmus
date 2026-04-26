from __future__ import annotations

from pathlib import Path

import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import slicing_planner


def test_python_planner_groups_prefix_family(tmp_path: Path) -> None:
    target = tmp_path / "sample.py"
    target.write_text(
        """
def normalize_value(x):
    return str(x).strip()

def build_alpha(x):
    return normalize_value(x)

def build_beta(x):
    return build_alpha(x).upper()

class Runner:
    def handle_one(self, x):
        return build_beta(x)

    def handle_two(self, x):
        return self.handle_one(x)
""".strip()
        + "\n",
        encoding="utf-8",
    )

    result = slicing_planner.analyze(target)

    names = [group.name for group in result["groups"]]
    assert "build_*" in names
    assert "handle_*" in names


def test_cpp_planner_reports_helper_fan_in(tmp_path: Path) -> None:
    target = tmp_path / "sample.cpp"
    target.write_text(
        """
namespace {
std::string trimThing(std::string value) {
    return value;
}
}

void Controller::ensureAlpha() {
    trimThing("a");
}

void Controller::ensureBeta() {
    ensureAlpha();
    trimThing("b");
}
""".strip()
        + "\n",
        encoding="utf-8",
    )

    result = slicing_planner.analyze(target)
    ensure = next(group for group in result["groups"] if group.name == "ensure_*")

    assert "trimThing" in ensure.helper_fan_in
    assert ensure.score > 0
