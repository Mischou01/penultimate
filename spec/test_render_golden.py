"""spec/render/ is what the desktop's stroke, equation and table layout compute today.

When this fails, the desktop's geometry moved: run ``spec/make_render_golden.py``,
``spec/make_math_golden.py`` or ``spec/make_table_golden.py`` and commit the
result with the change, and the Kotlin renderer's tests will say what the phone
has to follow.
"""

import importlib.util
import json

import pytest

pytestmark = pytest.mark.skipif(importlib.util.find_spec("PySide6") is None, reason="needs PySide6")


def test_stroke_geometry_is_current():
    import make_render_golden

    committed = json.loads(make_render_golden.OUT.read_text(encoding="utf-8"))
    assert make_render_golden.build() == committed


def test_math_layout_is_current():
    import make_math_golden

    committed = json.loads(make_math_golden.OUT.read_text(encoding="utf-8"))
    assert make_math_golden.build() == committed


def test_table_layout_is_current():
    import make_table_golden

    committed = json.loads(make_table_golden.OUT.read_text(encoding="utf-8"))
    assert make_table_golden.build() == committed


def test_accent_is_current():
    import make_accent_golden

    committed = json.loads(make_accent_golden.OUT.read_text(encoding="utf-8"))
    assert make_accent_golden.build() == committed
