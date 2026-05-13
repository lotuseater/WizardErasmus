#!/usr/bin/env python3
"""Focused tests for DAB's scripted visual locator helpers."""

from __future__ import annotations

import importlib.util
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
    draw.rectangle((82, 96, 220, 132), outline=(40, 40, 40), fill=(238, 238, 238), width=2)
    return image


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
