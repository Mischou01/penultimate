"""spec/fixtures/agenda_parse.json, history_snapshot.json, ink_edits.json,
highlight_edits.json, selection_edits.json, calendar_expand.json, tidy_edits.json, capture_pages.json, text_edits.json, search.json, graph.json and paper_sheets.json are what the desktop does today
with a typed event, with a snapshot of the fixture notebook, with a page ink was
drawn on and erased from, with PDF text marked by the highlighter, with a
selection moved or scaled, with other calendars' iCal feeds, with pages and sections
made, renamed, moved, deleted and restored, with a page made from
something captured on the phone, with a text box that is typed in and formatted, with a
search over typed text and handwriting, with the notebook drawn as a graph, and with pages cut into sheets of paper.

When this fails, the desktop changed: run the matching ``spec/make_*_golden.py``
and commit the result with the change; the phone's ``EventTextTest``,
``HistoryTest``, ``InkEditTest``, ``HighlightEditTest``, ``SelectionEditTest``, ``IcalTest``, ``TidyTest``, ``CaptureTest``, ``TextEditTest``, ``SearchTest``, ``GraphTest`` and ``PaperSheetsTest`` then say what it has to follow.
"""

import json

import make_agenda_golden


def test_event_parsing_is_current():
    committed = json.loads(make_agenda_golden.OUT.read_text(encoding="utf-8"))
    assert make_agenda_golden.build() == committed


def test_history_snapshot_is_current():
    import make_history_golden

    committed = json.loads(make_history_golden.OUT.read_text(encoding="utf-8"))
    assert make_history_golden.build() == committed


def test_ink_edits_are_current():
    import make_ink_golden

    committed = json.loads(make_ink_golden.OUT.read_text(encoding="utf-8"))
    assert make_ink_golden.build() == committed


def test_highlight_edits_are_current():
    import make_highlight_golden

    committed = json.loads(make_highlight_golden.OUT.read_text(encoding="utf-8"))
    assert make_highlight_golden.build() == committed


def test_selection_edits_are_current():
    # In a process of its own: the scene needs a QApplication, and the
    # fixture check before it already made a QGuiApplication here.
    import subprocess
    import sys

    import make_selection_golden

    built = subprocess.run(
        [sys.executable, "-c", "import json, make_selection_golden as m; print(json.dumps(m.build()))"],
        cwd=make_selection_golden.OUT.parents[1], capture_output=True, text=True, check=True,
    ).stdout
    committed = json.loads(make_selection_golden.OUT.read_text(encoding="utf-8"))
    assert json.loads(built) == committed


def test_calendar_expansion_is_current():
    import make_calendar_golden

    committed = json.loads(make_calendar_golden.OUT.read_text(encoding="utf-8"))
    assert make_calendar_golden.build() == committed


def test_tidy_edits_are_current():
    import make_tidy_golden

    committed = json.loads(make_tidy_golden.OUT.read_text(encoding="utf-8"))
    assert make_tidy_golden.build() == committed


def test_capture_pages_are_current():
    import make_capture_golden

    committed = json.loads(make_capture_golden.OUT.read_text(encoding="utf-8"))
    assert make_capture_golden.build() == committed


def test_text_edits_are_current(tmp_path):
    # In a process of its own, like the selection's: it needs a QApplication.
    import subprocess
    import sys

    import make_text_edit_golden

    out = tmp_path / "text_edits.json"
    subprocess.run([sys.executable, make_text_edit_golden.__file__, "--out", str(out)], check=True, capture_output=True)
    assert json.loads(out.read_text(encoding="utf-8")) == json.loads(make_text_edit_golden.OUT.read_text(encoding="utf-8"))


def test_search_is_current():
    import make_search_golden

    committed = json.loads(make_search_golden.OUT.read_text(encoding="utf-8"))
    assert json.loads(json.dumps(make_search_golden.build())) == committed


def test_paper_sheets_are_current():
    import make_paper_golden

    committed = json.loads(make_paper_golden.OUT.read_text(encoding="utf-8"))
    assert json.loads(json.dumps(make_paper_golden.build())) == committed


def test_graph_is_current():
    # In a process of its own, like the selection's: it needs a QApplication.
    import subprocess
    import sys

    import pytest
    import make_graph_golden

    built = json.loads(subprocess.run(
        [sys.executable, "-c", "import json, make_graph_golden as m; print(json.dumps(m.build()))"],
        cwd=make_graph_golden.HERE, capture_output=True, text=True, check=True,
    ).stdout)
    committed = json.loads(make_graph_golden.OUT.read_text(encoding="utf-8"))
    runs, kept = built["layout"].pop("runs"), committed["layout"].pop("runs")
    assert built == committed
    # Where dots come to lie is summed up in an order of the processor's choosing.
    assert [(r["after"], r["steps"]) for r in runs] == [(r["after"], r["steps"]) for r in kept]
    for run, was in zip(runs, kept):
        for at, want in zip(run["at"], was["at"], strict=True):
            assert at == pytest.approx(want, abs=1e-3)
