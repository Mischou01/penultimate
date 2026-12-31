"""MainWindow's templates that start by themselves (io/template_rules).

Looked at once a minute and whenever the Start page shows. A rule that asks
waits on the Start page's Ready to start card; one that doesn't is carried out
in the background, without leaving the page you are on.
"""

from __future__ import annotations

import functools
import time
from dataclasses import replace
from datetime import date, datetime, timedelta

from PySide6.QtCore import QTimer

from ...core import feature_use
from ...core.glass_dialog import glass_form, glass_info
from ...core.page_dates import edited_at
from ...core.undo import MEDIA, STROKE, TEXT, AddItems, Entry
from ...io import agenda as agenda_io
from ...io.file_io import save_page
from ...io.template_rules import (
    ADD,
    DAY,
    EVENT_ENDS,
    NEW_PAGE,
    PAGE_AGES,
    PAGE_COUNT,
    QUIET,
    Rule,
    World,
    delete_rule,
    list_rules,
    save_rule,
    sentence,
)
from ...io.templates import BLANK, FillIns, PageTemplate, find_template, page_from_template, place_below
from ...model.page import Page
from ..start_ready import ReadyItem

_LOOK_EVERY_MS = 60_000
_UNTOUCHED_S = 120.0
_MADE_KEPT = 60
_KINDS = {"media_items": MEDIA, "strokes": STROKE, "text_boxes": TEXT}


def _when_words(moment: datetime, *, clock: bool = True) -> str:
    words = f"{moment:%A} {moment.day} {moment:%B}"
    return f"{words}, {moment:%H:%M}" if clock else words


class TemplateRulesMixin:
    _rule_timer: QTimer | None = None

    def _start_rule_timer(self) -> None:
        self._rule_timer = QTimer(self)
        self._rule_timer.setInterval(_LOOK_EVERY_MS)
        self._rule_timer.timeout.connect(self._check_rules)
        self._rule_timer.start()
        self._start_page.ready_started.connect(self._on_ready_started)
        self._start_page.ready_skipped.connect(self._on_ready_skipped)

    def _rules(self) -> list[Rule]:
        return list_rules(self.current_workspace_path)

    def _rule_world(self) -> World:
        """What rules look at, each part of it read at most once."""
        path = self.current_workspace_path
        own = agenda_io.load(path) if path else agenda_io.Agenda()
        by_rule = {uid for rule in self._rules() for uid in rule.made}

        def events_on(day: date) -> list:
            others = [e for e in self._calendars.events_on(day) if not e.all_day]
            return [*own.events_on(day), *others]

        def pages(section_uid: str) -> list[Page]:
            return [
                page
                for section in self._notebook.sections
                if (section.uid == section_uid if section_uid else not section.hidden)
                for page in section.pages
            ]

        @functools.cache
        def pages_made(section_uid: str) -> list[datetime]:
            return [
                datetime.fromtimestamp(page.created_at)
                for page in pages(section_uid)
                if page.created_at and page.uid not in by_rule
            ]

        @functools.cache
        def last_written(section_uid: str) -> datetime | None:
            # A page a rule made and nobody touched is not writing.
            stamps = [
                stamp
                for page in pages(section_uid)
                if (stamp := edited_at(page))
                and not (page.uid in by_rule and stamp - page.created_at < _UNTOUCHED_S)
            ]
            return datetime.fromtimestamp(max(stamps)) if stamps else None

        return World(events_on, pages_made, last_written)

    # ── Coming due ───────────────────────────────────────────────────
    def _due_rules(self) -> list[tuple[Rule, PageTemplate, datetime]]:
        rules = [r for r in self._rules() if r.on]
        if not rules:
            return []
        now, world = datetime.now(), self._rule_world()
        due = []
        for rule in rules:
            template = find_template(self.current_workspace_path, rule.template)
            if template is None or not self._rule_has_a_place(rule):
                continue
            moment = rule.due(now, world)
            if moment is not None:
                due.append((rule, template, moment))
        return due

    def _rule_has_a_place(self, rule: Rule) -> bool:
        if rule.action == ADD:
            return self._workspace.locate_page(rule.page) is not None
        return self._notebook.find_section(rule.section) is not None

    def _check_rules(self) -> None:
        if self._closing or not self.current_workspace_path:
            return
        waiting = []
        for rule, template, moment in self._due_rules():
            if rule.ask:
                waiting.append(self._ready_item(rule, template, moment))
            else:
                self._carry_out(rule, template, moment)
        self._start_page.set_ready(waiting)

    def _ready_item(self, rule: Rule, template: PageTemplate, moment: datetime) -> ReadyItem:
        when = f"{moment:%a} {moment.day} {moment:%b}"
        if rule.action == ADD:
            page = self._notebook.find_page(*self._workspace.locate_page(rule.page))
            return ReadyItem(rule.uid, template.name, f"To the end of {page.title}  ·  {when}", "Add")
        section = self._notebook.find_section(rule.section)
        title = self._fill_ins_for(section, when=rule.day_of(moment)).expand(template.title)
        return ReadyItem(rule.uid, title or template.name, f"In {section.title}  ·  {when}", "Start")

    def _on_ready_started(self, uid: str) -> None:
        for rule, template, moment in self._due_rules():
            if rule.uid == uid:
                location = self._carry_out(rule, template, moment)
                if location is not None:
                    self._sidebar.select_page(*location)
                    if rule.action == NEW_PAGE:
                        QTimer.singleShot(0, lambda: self._scene.edit_title_blank(BLANK))
        self._check_rules()

    def _on_ready_skipped(self, uid: str) -> None:
        for rule, _template, moment in self._due_rules():
            if rule.uid == uid:
                self._mark_rule_done(rule, moment)
        self._check_rules()

    def _mark_rule_done(self, rule: Rule, moment: datetime) -> None:
        save_rule(self.current_workspace_path, replace(rule, done=moment.isoformat()))

    def _carry_out(
        self, rule: Rule, template: PageTemplate, moment: datetime
    ) -> tuple[str, str] | None:
        """Do what *rule* says, for *moment*; where it landed."""
        try:
            # Marked first: a page that cannot be written must not be tried
            # again every minute.
            if rule.action == ADD:
                self._mark_rule_done(rule, moment)
                return self._add_template_to_page(rule.page, template, rule.day_of(moment))
            section = self._notebook.find_section(rule.section)
            fill = self._fill_ins_for(section, when=rule.day_of(moment))
            page = page_from_template(template, template.name, fill)
            made = (*rule.made, page.uid)[-_MADE_KEPT:]
            self._mark_rule_done(replace(rule, made=made), moment)
            section.pages.append(page)
            section.touch()
            self._notebook.touch()
            save_page(self.current_workspace_path, section.title, page, section.uid)
            self._checkpoint_section_metadata()
        except OSError as exc:
            print(f"Template rule failed: {exc}")
            return None
        self._sidebar.refresh()
        return section.uid, page.uid

    def _add_template_to_page(
        self, page_uid: str, template: PageTemplate, when: date
    ) -> tuple[str, str] | None:
        location = self._workspace.locate_page(page_uid)
        if location is None:
            return None
        section, page = self._notebook.find_section(location[0]), self._notebook.find_page(*location)
        pane = self._pane_for_page(page)
        if pane is not None:
            pane.scene.sync_text_items_to_model()
        elif not page.is_loaded:
            page.load_content(self.current_workspace_path)
        n = next(i for i, p in enumerate(section.pages) if p is page) + 1
        source = page_from_template(template, "", FillIns(when=when, section=section.title, n=n))
        source.resolve_assets(self.current_workspace_path)
        sheets = page.sheet_count
        self._insert_placed(page, place_below(page, source), pane)
        if pane is not None:
            if page.sheet_count != sheets:
                pane.scene.recalculate_scene_rect()
            self._mark_dirty_for(pane)
        else:
            page.modified_at = time.time()
            save_page(self.current_workspace_path, section.title, page, section.uid)
        self._notebook.touch()
        return location

    @staticmethod
    def _insert_placed(page: Page, placed: list, pane) -> None:
        entries = []
        for name, item in placed:
            models = getattr(page, name)
            if pane is None:
                models.append(item)
                continue
            entries.append(Entry(_KINDS[name], item, len(models)))
            pane.scene.insert_model(page, _KINDS[name], item, len(models))
        if entries:
            pane.scene.push_command(AddItems(entries, text="Add template"))
            pane.scene.ensure_scene_rect_covers_non_fixed_content()

    # ── Setting one up ───────────────────────────────────────────────
    def _rule_words(self, rule: Rule) -> str:
        section = self._notebook.find_section(rule.section)
        location = self._workspace.locate_page(rule.page) if rule.page else None
        page = self._notebook.find_page(*location) if location else None
        source = self._notebook.find_section(rule.source) if rule.source else None
        return sentence(
            rule,
            section=section.title if section else "",
            page=page.title if page else "",
            source=source.title if source else "",
        )

    def _rule_next(self, rule: Rule, world: World) -> str:
        if rule.when == PAGE_COUNT:
            step = max(1, rule.amount)
            left = step - len(world.pages_made(rule.source)) % step
            return "Next: with the next new page" if left == 1 else f"Next: in {left} new pages"
        moment = rule.next(datetime.now(), world)
        if moment is None and rule.when == PAGE_AGES:
            return "Waits for the next new page"
        if moment is None and rule.when == QUIET:
            if world.last_written(rule.source) is None:
                return "Waits until something is written there"
            return "That long has passed already. Waits for new writing there first"
        if moment is None:
            return "Nothing coming up in the next five weeks"
        words = _when_words(moment, clock=moment.hour + moment.minute > 0)
        return f"Next, if nothing is written: {words}" if rule.when == QUIET else f"Next: {words}"

    def _rule_choices(self, world: World):
        from ..template_rules_view import RuleChoices

        seen: dict[str, str] = {}
        for ahead in range(-7, 36):
            for event in world.events_on(date.today() + timedelta(days=ahead)):
                title = " ".join(event.title.split())
                if title:
                    seen.setdefault(title.casefold(), title)
        titles = sorted(seen.values(), key=str.casefold)
        sections = self._sidebar.section_choices()
        return RuleChoices(
            templates=[(t.name, t.uid) for t in self._templates()],
            events=[(title, title) for title in titles],
            sections=[(s.title, s.uid) for s, _label in sections],
            pages=[(s.title, [(p.title, p.uid) for p in s.pages]) for s, _label in sections if s.pages],
        )

    def _edit_rule(self, uid: str, template: str = "") -> None:
        """Set up a new one (*uid* "") for *template*, or change one."""
        from ..template_rules_view import RuleForm

        if not self.current_workspace_path:
            return
        world = self._rule_world()
        choices = self._rule_choices(world)
        if not choices.templates or not choices.sections:
            glass_info(self, "Starts by Itself", "Make a template and a section first.")
            return
        rule = next((r for r in self._rules() if r.uid == uid), None)
        new = rule is None
        if new:
            here = self._scene.current_page
            location = self._workspace.locate_page(here.uid) if here is not None else None
            home = self._home_section_of(template)
            rule = Rule(
                template=template or choices.templates[0][1],
                when=EVENT_ENDS if choices.events else DAY,
                event=choices.events[0][1] if choices.events else "",
                section=home.uid if home is not None else (location[0] if location else ""),
            )
        elif rule.event and rule.event not in {t for t, _v in choices.events}:
            choices.events.insert(0, (rule.event, rule.event))  # not on for now, but still chosen
        form = RuleForm(rule, choices, lambda r: self._rule_next(r, world))
        buttons = [("Cancel", None, "ghost"), ("Add" if new else "Save", "save", "primary")]
        if not new:
            buttons.insert(0, ("Remove", "remove", "ghost"))
        answer = glass_form(self, "Start by Itself", form, buttons=buttons)
        if answer == "save":
            wanted = form.value()
            # Changed rules look ahead from now, not back at what they missed.
            save_rule(
                self.current_workspace_path,
                replace(wanted, done=datetime.now().isoformat(timespec="seconds")),
            )
            feature_use.mark("templates")
        elif answer == "remove":
            delete_rule(self.current_workspace_path, rule.uid)
        else:
            return
        self._after_rules_changed()

    def _on_rule_toggled(self, uid: str, on: bool) -> None:
        rule = next((r for r in self._rules() if r.uid == uid), None)
        if rule is None:
            return
        # Back on, it starts afresh rather than with what it slept through.
        done = datetime.now().isoformat(timespec="seconds") if on else rule.done
        save_rule(self.current_workspace_path, replace(rule, on=on, done=done))
        self._after_rules_changed()

    def _after_rules_changed(self) -> None:
        self._refresh_rules_view()
        self._sync_template_editor()
        self._check_rules()

    def _refresh_rules_view(self) -> None:
        panel = self._templates_panel
        if panel is None or not panel.is_open():
            return
        from ..template_rules_view import RuleRow

        world = self._rule_world()
        names = {t.uid: t.name for t in self._templates()}
        panel.automatic().set_rules(
            [
                RuleRow(
                    r.uid, names[r.template], self._rule_words(r),
                    self._rule_next(r, world) if r.on else "Off", r.on,
                )
                for r in self._rules()
                if r.template in names
            ],
            can_add=bool(names),
        )
