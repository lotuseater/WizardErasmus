#!/usr/bin/env python3
"""Focused tests for DAB's scripted visual locator helpers."""

from __future__ import annotations

import importlib.util
import time
from pathlib import Path

import pytest

PIL_IMAGE = pytest.importorskip("PIL.Image")
from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[2]
DAB_PATH = ROOT / "src" / "automation" / "python" / "dab.py"


def load_dab():
    spec = importlib.util.spec_from_file_location("_test_dab_visual", DAB_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def canary_image():
    image = Image.new("RGB", (360, 180), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((28, 42, 50, 64), outline="black", width=2)
    draw.rectangle((82, 40, 300, 68), outline=(50, 50, 50), width=2)
    draw.rectangle((82, 72, 300, 92), outline=(50, 50, 50), width=2)
    draw.polygon([(282, 80), (292, 80), (287, 86)], fill=(35, 35, 35))
    draw.rectangle((82, 96, 220, 132), outline=(40, 40, 40), fill=(238, 238, 238), width=2)
    return image


def challenge_image():
    image = Image.new("RGB", (420, 180), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((24, 36, 350, 96), outline=(45, 45, 45), fill=(252, 252, 252), width=2)
    draw.rectangle((44, 54, 70, 80), outline="black", fill="white", width=2)
    draw.line((50, 68, 56, 74, 66, 58), fill=(35, 35, 35), width=2)
    draw.rectangle((84, 54, 304, 80), outline=(215, 215, 215), fill=(246, 246, 246), width=1)
    return image


def semantic_control_image():
    image = Image.new("RGB", (420, 230), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((24, 34, 46, 56), outline="black", fill="white", width=2)
    draw.text((58, 34), "Enable logs", fill=(25, 25, 25))
    draw.text((24, 86), "Name", fill=(25, 25, 25))
    draw.rectangle((92, 78, 310, 108), outline=(45, 45, 45), fill="white", width=2)
    draw.text((24, 132), "Mode", fill=(25, 25, 25))
    draw.rectangle((92, 124, 310, 154), outline=(45, 45, 45), fill="white", width=2)
    draw.text((104, 130), "Automatic", fill=(25, 25, 25))
    draw.polygon([(286, 136), (298, 136), (292, 144)], fill=(30, 30, 30))
    draw.rectangle((92, 174, 178, 208), outline=(45, 45, 45), fill=(238, 238, 238), width=2)
    draw.text((118, 184), "Apply", fill=(25, 25, 25))
    return image


def semantic_text_elements():
    return [
        {"text": "Enable logs", "rect": {"left": 58, "top": 32, "right": 145, "bottom": 58}, "source": "fixture"},
        {"text": "Name", "rect": {"left": 24, "top": 84, "right": 70, "bottom": 108}, "source": "fixture"},
        {"text": "Mode", "rect": {"left": 24, "top": 130, "right": 68, "bottom": 154}, "source": "fixture"},
        {"text": "Automatic", "rect": {"left": 104, "top": 128, "right": 180, "bottom": 152}, "source": "fixture"},
        {"text": "Apply", "rect": {"left": 118, "top": 182, "right": 158, "bottom": 204}, "source": "fixture"},
    ]


def assert_near(actual, expected, tolerance=3):
    assert abs(actual - expected) <= tolerance


def test_locate_visual_detects_checkbox_box_and_inner_box():
    dab = load_dab()

    candidates = dab._locate_visual_candidates(canary_image(), "checkbox", max_candidates=3)

    assert candidates
    best = candidates[0]
    assert best["kind"] == "checkbox"
    assert_near(best["rect"]["left"], 27)
    assert_near(best["rect"]["top"], 41)
    assert_near(best["rect"]["width"], 24)
    assert_near(best["rect"]["height"], 24)
    assert best["inner_rect"]["left"] > best["rect"]["left"]
    assert best["inner_rect"]["right"] < best["rect"]["right"]
    assert best["center"] == {"x": 39, "y": 53}
    assert best["outer_rect"] == best["rect"]
    assert best["click_point"] == best["center"]


def test_locate_visual_detects_input_inside_roi():
    dab = load_dab()

    candidates = dab._locate_visual_candidates(
        canary_image(),
        "input",
        max_candidates=1,
        roi=(70, 30, 250, 50),
    )

    assert len(candidates) == 1
    rect = candidates[0]["rect"]
    assert_near(rect["left"], 81)
    assert_near(rect["top"], 39)
    assert rect["width"] > 200
    assert rect["height"] >= 28


def test_locate_visual_detects_dropdown_with_arrow():
    dab = load_dab()

    candidates = dab._locate_visual_candidates(
        canary_image(),
        "dropdown",
        max_candidates=1,
        roi=(70, 66, 250, 34),
    )

    assert len(candidates) == 1
    best = candidates[0]
    assert best["kind"] == "dropdown"
    assert best["has_dropdown_arrow"] is True
    assert_near(best["rect"]["left"], 81)
    assert_near(best["rect"]["top"], 71)
    assert best["outer_rect"] == best["rect"]
    assert best["click_point"] == best["center"]


def test_locate_visual_all_aggregates_standard_controls():
    dab = load_dab()

    candidates = dab._locate_visual_candidates(canary_image(), "all", max_candidates=8)
    kinds = {candidate["kind"] for candidate in candidates}

    assert {"checkbox", "dropdown", "input", "button"}.issubset(kinds)
    assert all(candidate["outer_rect"] and candidate["click_point"] for candidate in candidates)


def test_semantic_control_map_infers_labels_from_text_elements():
    dab = load_dab()

    result = dab._build_semantic_control_map(
        semantic_control_image(),
        kind="all",
        max_candidates=20,
        text_elements=semantic_text_elements(),
    )
    controls = result["controls"]

    checkbox = next(c for c in controls if c["kind"] == "checkbox" and c["name"] == "Enable logs")
    assert checkbox["label_source"] == "fixture"
    assert checkbox["click_point"]["x"] < checkbox["label_rect"]["left"]

    field = next(c for c in controls if c["kind"] == "input" and c["name"] == "Name")
    assert field["outer_rect"]["left"] > field["label_rect"]["right"]

    dropdown = next(c for c in controls if c["kind"] == "dropdown" and c["name"] == "Mode")
    assert dropdown["value"] == "Automatic"
    assert dropdown["has_dropdown_arrow"] is True

    button = next(c for c in controls if c["kind"] == "button" and c["name"] == "Apply")
    assert button["label_source"] == "fixture"
    assert button["click"] == [button["click_point"]["x"], button["click_point"]["y"]]


def test_semantic_map_uses_fast_uia_path_for_large_rich_windows():
    dab = load_dab()
    image = Image.new("RGB", (1200, 900), "white")
    uia_controls = []
    for i in range(16):
        left = 20 + (i % 4) * 160
        top = 30 + (i // 4) * 60
        rect = {"left": left, "top": top, "right": left + 120, "bottom": top + 34, "width": 120, "height": 34}
        uia_controls.append({
            "kind": "button",
            "name": f"Action {i}",
            "text": f"Action {i}",
            "label_source": "uia",
            "source_layers": ["uia"],
            "confidence": 0.95,
            "score": 0.95,
            "rect": rect,
            "outer_rect": rect,
            "inner_rect": rect,
            "center": {"x": left + 60, "y": top + 17},
            "click_point": {"x": left + 60, "y": top + 17},
        })

    result = dab._build_semantic_control_map(image, kind="all", max_candidates=80, uia_controls=uia_controls)

    assert len(result["controls"]) == 16
    assert result["timing_ms"]["visual"] == 0.0
    assert result["controls"][0]["source_layers"] == ["uia"]


def test_standard_control_locator_runs_in_milliseconds_on_large_surface():
    dab = load_dab()
    image = Image.new("RGB", (1280, 900), "white")
    draw = ImageDraw.Draw(image)
    text_elements = []
    for i in range(16):
        y = 34 + i * 48
        draw.rectangle((32, y, 54, y + 22), outline="black", fill="white", width=2)
        label = f"Enable {i}"
        draw.text((66, y - 1), label, fill=(25, 25, 25))
        text_elements.append({"text": label, "rect": {"left": 66, "top": y - 3, "right": 145, "bottom": y + 24}, "source": "fixture"})
        draw.text((220, y + 1), f"Field {i}", fill=(25, 25, 25))
        text_elements.append({"text": f"Field {i}", "rect": {"left": 220, "top": y - 1, "right": 285, "bottom": y + 25}, "source": "fixture"})
        draw.rectangle((300, y - 4, 620, y + 28), outline=(45, 45, 45), fill="white", width=2)
        draw.text((690, y + 1), f"Mode {i}", fill=(25, 25, 25))
        text_elements.append({"text": f"Mode {i}", "rect": {"left": 690, "top": y - 1, "right": 750, "bottom": y + 25}, "source": "fixture"})
        draw.rectangle((770, y - 4, 1090, y + 28), outline=(45, 45, 45), fill="white", width=2)
        draw.polygon([(1065, y + 8), (1077, y + 8), (1071, y + 16)], fill=(30, 30, 30))

    started = time.perf_counter()
    result = dab._build_semantic_control_map(
        image,
        kind="all",
        max_candidates=80,
        text_elements=text_elements,
    )
    elapsed_ms = (time.perf_counter() - started) * 1000

    assert len(result["controls"]) >= 48
    assert result["timing_ms"]["algorithm"] < 350
    assert elapsed_ms < 380


def test_locate_visual_detects_capture_outer_inner_click_point_quickly():
    dab = load_dab()
    image = challenge_image()

    started = time.perf_counter()
    candidates = dab._locate_visual_candidates(image, "captcha", max_candidates=3)
    elapsed_ms = (time.perf_counter() - started) * 1000

    assert candidates
    best = candidates[0]
    assert best["kind"] == "captcha"
    assert_near(best["outer_rect"]["left"], 23)
    assert_near(best["outer_rect"]["top"], 35)
    assert_near(best["outer_rect"]["right"], 351)
    assert_near(best["outer_rect"]["bottom"], 97)
    assert_near(best["inner_rect"]["left"], 43)
    assert_near(best["inner_rect"]["top"], 53)
    assert_near(best["inner_rect"]["width"], 28)
    assert_near(best["inner_rect"]["height"], 28)
    assert_near(best["click_point"]["x"], 57)
    assert_near(best["click_point"]["y"], 67)
    assert elapsed_ms < 25


def test_rect_offscreen_uses_virtual_screen_intersection():
    dab = load_dab()

    assert dab._rect_intersects(
        {"left": 0, "top": 0, "right": 10, "bottom": 10},
        {"left": 5, "top": 5, "right": 15, "bottom": 15},
    )
    assert not dab._rect_intersects(
        {"left": 0, "top": 0, "right": 10, "bottom": 10},
        {"left": 10, "top": 10, "right": 15, "bottom": 15},
    )
