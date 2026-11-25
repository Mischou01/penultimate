"""Record what the desktop's sync engine does, round by round, in small notebooks.

``spec/sync_scenarios/scenarios.json`` holds, per scenario, the last state both
sides agreed on, what the folder and the cloud hold now, and what
``src/io/cloud_sync.sync_once`` leaves on each side afterwards (spec/format.md
§13). The phone's two-way mirror is tested against it.

How a scenario becomes a round (the Kotlin test builds it the same way):
- every file is UTF-8 text; ``rev`` of a text is ``"h:" + sha256[:16]``, which is
  what the in-memory cloud reports unless ``remote_revs`` says otherwise;
- ``base`` (or null for a first sync) becomes ``SyncState.files`` with
  ``{"d": sha256(text), "m": 0, "s": 0, "r": rev(text)}`` per file, and
  ``bases`` for the merged files (workspace.json, section.json, agenda.json);
- ``sent`` entries are ``{"text" | "rev"}``: ``d`` is sha256 of the text;
- a conflict copy's time stamp is written ``<stamp>``.
``then`` is what a second round moves straight after: settled means zero.

    .venv/bin/python spec/make_sync_scenarios.py
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT = Path(__file__).resolve().parent / "sync_scenarios" / "scenarios.json"
_STAMP = re.compile(r"\d{8}-\d{6}")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def rev(text: str) -> str:
    return "h:" + sha(text)[:16]


def _js(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


class MemRemote:
    def __init__(self, files: dict[str, str], revs: dict[str, str]):
        self.files = dict(files)
        self.revs = {rel: revs.get(rel, rev(text)) for rel, text in files.items()}

    def listing(self):
        from src.io.drive import RemoteFile

        return {rel: RemoteFile(rel, rel, len(t.encode()), self.revs[rel]) for rel, t in self.files.items()}

    def fetch(self, entry, target: Path) -> None:
        target.write_text(self.files[entry.rel], encoding="utf-8")

    def put(self, rel: str, source: Path):
        from src.io.drive import RemoteFile

        text = source.read_text(encoding="utf-8")
        self.files[rel], self.revs[rel] = text, rev(text)
        return RemoteFile(rel, rel, len(text.encode()), self.revs[rel])

    def remove(self, entry) -> None:
        self.files.pop(entry.rel)
        self.revs.pop(entry.rel)


def _norm(rel: str) -> str:
    return _STAMP.sub("<stamp>", rel)


def _read_tree(root: Path) -> dict[str, str]:
    from src.io import cloud_sync

    return {
        _norm(p.relative_to(root).as_posix()): p.read_text(encoding="utf-8")
        for p in sorted(root.rglob("*"))
        if p.is_file() and not cloud_sync.skipped(p.relative_to(root).as_posix())
    }


def run(scenario: dict) -> dict:
    from src.io import cloud_sync

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp, "notebook")
        root.mkdir()
        for rel, text in scenario["local"].items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        remote = MemRemote(scenario["remote"], scenario.get("remote_revs", {}))
        state = cloud_sync.SyncState(Path(tmp, "state.json"))
        for rel, text in (scenario.get("base") or {}).items():
            state.files[rel] = {"d": sha(text), "m": 0, "s": 0, "id": rel, "r": rev(text)}
            if cloud_sync._is_merged(rel):
                state.bases[rel] = text
        for rel, sent in scenario.get("sent", {}).items():
            state.sent[rel] = {"d": sha(sent["text"]) if "text" in sent else None, "r": sent.get("rev")}

        expect: dict = {}
        try:
            report = cloud_sync.sync_once(root, remote, state)
        except cloud_sync.SyncError as exc:
            expect["error"] = str(exc)
        else:
            expect["report"] = {
                "uploaded": report.uploaded,
                "downloaded": report.downloaded,
                "deleted_here": report.deleted_here,
                "deleted_there": report.deleted_there,
                "conflicts": report.conflicts,
            }
        expect["local"] = _read_tree(root)
        expect["remote"] = {_norm(rel): text for rel, text in sorted(remote.files.items())}
        expect["state"] = {
            _norm(rel): {"d": e["d"], "r": e["r"]} for rel, e in sorted(state.files.items())
        }
        expect["bases"] = dict(sorted(state.bases.items()))
        expect["sent"] = dict(sorted(state.sent.items()))
        if "error" not in expect:
            again = cloud_sync.sync_once(root, remote, state)
            expect["then"] = again.moved + again.conflicts
        return expect


# ── The notebooks ────────────────────────────────────────────────────

WS = _js({"version": 3, "uid": "nb", "title": "Q13", "section_order": ["s1", "s2"]})
WS_OTHER = _js({"version": 3, "uid": "other", "title": "Holiday", "section_order": []})
SEC = _js({"uid": "s1", "title": "Chemie", "hidden": False, "page_order": ["a", "b"]})
PAGE_A = '{"uid":"a","title":"Säuren","strokes":[]}'
PAGE_B = '{"uid":"b","title":"Basen","strokes":[]}'
AGENDA = _js({"version": 1, "todos": [
    {"text": "Referat", "done_at": 0.0, "uid": "t1", "edited": 10.0, "rank": 1.0},
    {"text": "Physik", "done_at": 0.0, "uid": "t2", "edited": 10.0, "rank": 2.0},
], "events": []})

NB = {"workspace.json": WS, "Chemie/section.json": SEC, "Chemie/a.page": PAGE_A, "Chemie/b.page": PAGE_B}


def nb(**changes) -> dict[str, str]:
    """The base notebook with files replaced (a value) or removed (None)."""
    out = dict(NB)
    for key, text in changes.items():
        rel = key.replace("__", "/").replace("_dot_", ".")
        if text is None:
            out.pop(rel, None)
        else:
            out[rel] = text
    return out


def with_files(base: dict[str, str], **files) -> dict[str, str]:
    out = dict(base)
    out.update({k.replace("__", "/").replace("_dot_", "."): v for k, v in files.items()})
    return out


def page(uid: str, title: str) -> str:
    return json.dumps({"uid": uid, "title": title, "strokes": []}, ensure_ascii=False, separators=(",", ":"))


def section(**fields) -> str:
    data = {"uid": "s1", "title": "Chemie", "hidden": False, "page_order": ["a", "b"]}
    data.update(fields)
    return _js(data)


def agenda(*todos) -> str:
    return _js({"version": 1, "todos": list(todos), "events": []})


def todo(uid, text, edited, done=0.0, rank=1.0):
    return {"text": text, "done_at": done, "uid": uid, "edited": edited, "rank": rank}


MANY = {f"Chemie/p{i}.page": page(f"p{i}", f"Seite {i}") for i in range(30)}

SCENARIOS: list[dict] = [
    dict(name="first sync into an empty folder", base=None, local={}, remote=NB),
    dict(name="first sync into an empty cloud folder", base=None, local=NB, remote={}),
    dict(name="first sync, both sides hold the same notebook", base=None, local=NB, remote=NB),
    dict(name="first sync, a page differs: the cloud's becomes a conflict copy",
         base=None, local=nb(Chemie__a_dot_page=page("a", "Säuren (Laptop)")), remote=NB),
    dict(name="first sync, a different notebook in the cloud is refused",
         base=None, local=NB, remote={**NB, "workspace.json": WS_OTHER}),
    dict(name="a page edited here goes up", base=NB,
         local=nb(Chemie__a_dot_page=page("a", "Säuren 2")), remote=NB),
    dict(name="a page edited there comes down", base=NB,
         local=NB, remote=nb(Chemie__a_dot_page=page("a", "Säuren 2"))),
    dict(name="a page deleted here goes there too", base=NB,
         local=nb(Chemie__b_dot_page=None), remote=NB),
    dict(name="a section deleted there goes here, its folder with it",
         base=with_files(NB, Bio__section_dot_json=_js({"uid": "s2", "page_order": ["c"]}), Bio__c_dot_page=page("c", "Zelle")),
         local=with_files(NB, Bio__section_dot_json=_js({"uid": "s2", "page_order": ["c"]}), Bio__c_dot_page=page("c", "Zelle")),
         remote=NB),
    dict(name="edited here, deleted there: the edit stays and goes up", base=NB,
         local=nb(Chemie__b_dot_page=page("b", "Basen 2")), remote=nb(Chemie__b_dot_page=None)),
    dict(name="deleted here, edited there: the edit comes back", base=NB,
         local=nb(Chemie__b_dot_page=None), remote=nb(Chemie__b_dot_page=page("b", "Basen 2"))),
    dict(name="deleted on both sides: forgotten", base=NB,
         local=nb(Chemie__b_dot_page=None), remote=nb(Chemie__b_dot_page=None)),
    dict(name="a page edited on both sides: ours keeps the name, theirs is a conflict copy", base=NB,
         local=nb(Chemie__a_dot_page=page("a", "Säuren (Laptop)")),
         remote=nb(Chemie__a_dot_page=page("a", "Säuren (Phone)"))),
    dict(name="a page edited the same way on both sides", base=NB,
         local=nb(Chemie__a_dot_page=page("a", "Säuren 2")),
         remote=nb(Chemie__a_dot_page=page("a", "Säuren 2"))),
    dict(name="section renamed here, reordered there: both survive", base=NB,
         local=nb(Chemie__section_dot_json=section(title="Chemie LK")),
         remote=nb(Chemie__section_dot_json=section(page_order=["b", "a"]))),
    dict(name="a page added on each side: both woven into the order",
         base=NB,
         local=with_files(nb(Chemie__section_dot_json=section(page_order=["a", "c", "b"])), Chemie__c_dot_page=page("c", "Salze")),
         remote=with_files(nb(Chemie__section_dot_json=section(page_order=["d", "a", "b"])), Chemie__d_dot_page=page("d", "Ester"))),
    dict(name="a page deleted here stays deleted when the cloud reordered",
         base=NB,
         local=nb(Chemie__section_dot_json=section(page_order=["a"]), Chemie__b_dot_page=None),
         remote=nb(Chemie__section_dot_json=section(page_order=["b", "a"]))),
    dict(name="workspace: a section added on each side, unknown keys kept",
         base=NB,
         local=nb(workspace_dot_json=_js({"version": 3, "uid": "nb", "title": "Q13", "section_order": ["s1", "s2", "s3"]})),
         remote=nb(workspace_dot_json=_js({"version": 3, "uid": "nb", "title": "Q13 – 2026", "section_order": ["s0", "s1", "s2"], "future": {"kept": True}}))),
    dict(name="a section file unreadable here: the cloud's stands", base=NB,
         local=nb(Chemie__section_dot_json='{"uid": "s1", "tit'),
         remote=nb(Chemie__section_dot_json=section(title="Chemie LK"))),
    dict(name="a section file unreadable there: ours stands", base=NB,
         local=nb(Chemie__section_dot_json=section(title="Chemie LK")),
         remote=nb(Chemie__section_dot_json="[1, 2]")),
    dict(name="agenda: a to-do ticked here, another added there",
         base=with_files(NB, agenda_dot_json=AGENDA),
         local=with_files(NB, agenda_dot_json=agenda(todo("t1", "Referat", 20.0, done=20.0), todo("t2", "Physik", 10.0, rank=2.0))),
         remote=with_files(NB, agenda_dot_json=agenda(todo("t1", "Referat", 10.0), todo("t2", "Physik", 10.0, rank=2.0), todo("t3", "Ölwechsel", 15.0, rank=3.0)))),
    dict(name="agenda: one to-do edited on both sides, the later edit wins; one removed there",
         base=with_files(NB, agenda_dot_json=AGENDA),
         local=with_files(NB, agenda_dot_json=agenda(todo("t1", "Referat (Laptop)", 30.0), todo("t2", "Physik", 10.0, rank=2.0))),
         remote=with_files(NB, agenda_dot_json=agenda(todo("t1", "Referat (Phone)", 25.0)))),
    dict(name="agenda: a first sync merges with no base",
         base=None,
         local=with_files(NB, agenda_dot_json=agenda(todo("t1", "Referat", 10.0))),
         remote=with_files(NB, agenda_dot_json=agenda(todo("t2", "Physik", 12.0)))),
    dict(name="an asset of one name on both sides is the same asset",
         base=None, local=with_files(NB, assets__abc_dot_png="here"), remote=with_files(NB, assets__abc_dot_png="there")),
    dict(name="other files changed on both sides: ours wins", base=with_files(NB, _dot_trash__index_dot_json="[]"),
         local=with_files(NB, _dot_trash__index_dot_json='["a"]'), remote=with_files(NB, _dot_trash__index_dot_json='["b"]')),
    dict(name="a conflict copy is a plain file, never a merge",
         base=with_files(NB, **{"Chemie__a.penultimate-conflict-20261101-101010.page": page("a", "old")}),
         local=with_files(NB, **{"Chemie__a.penultimate-conflict-20261101-101010.page": page("a", "mine")}),
         remote=with_files(NB, **{"Chemie__a.penultimate-conflict-20261101-101010.page": page("a", "theirs")})),
    dict(name="only the cloud's revision moved: nothing comes down", base=NB, local=NB, remote=NB,
         remote_revs={"Chemie/a.page": "h:renumbered"}),
    dict(name="our own unrecorded upload in the cloud reads as ours, not news",
         base=NB, local=nb(Chemie__a_dot_page=page("a", "Säuren 3")),
         remote=nb(Chemie__a_dot_page=page("a", "Säuren 2")),
         sent={"Chemie/a.page": {"text": page("a", "Säuren 2"), "rev": rev(page("a", "Säuren 2"))}}),
    dict(name="our own upload found by its content when the revision is unknown",
         base=NB, local=nb(Chemie__a_dot_page=page("a", "Säuren 3")),
         remote=nb(Chemie__a_dot_page=page("a", "Säuren 2")),
         sent={"Chemie/a.page": {"text": page("a", "Säuren 2")}}),
    dict(name="device litter and history are never synced", base=NB,
         local=with_files(NB, _dot_history__a__1="old", _dot_DS_Store="x", Chemie__a_dot_page_dot_tmp="half"),
         remote=with_files(NB, Thumbs_dot_db="x", _dot_stignore="x")),
    dict(name="most of the notebook gone from the cloud deletes nothing here",
         base={**NB, **MANY}, local={**NB, **MANY}, remote=NB),
    dict(name="most of the notebook gone from this folder deletes nothing there",
         base={**NB, **MANY}, local=NB, remote={**NB, **MANY}),
    dict(name="the folder lost its workspace.json", base=NB, local=nb(workspace_dot_json=None), remote=NB),
    dict(name="the notebook gone from the cloud", base=NB, local=NB, remote={}),
]


def build() -> list[dict]:
    out = []
    for s in SCENARIOS:
        entry = {k: s[k] for k in ("name", "base", "local", "remote")}
        for k in ("remote_revs", "sent"):
            if k in s:
                entry[k] = s[k]
        entry["expect"] = run(s)
        out.append(entry)
    return out


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(build(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(SCENARIOS)} scenarios → {OUT.relative_to(ROOT)}")
