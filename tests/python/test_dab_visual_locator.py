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
