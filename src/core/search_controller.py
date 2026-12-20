"""Searching the notebook, and finding the match again once you get there.

Last of the five Phase 3 controllers, and the thinnest, because most of the
work was already out of the window: :mod:`.text_search` does the matching and
has been Qt-free from the start. What was left behind in the shell was the part
that is easy to get subtly wrong — making sure there is something to search
before searching it.

Two things have to happen first, and neither is obvious from the call site:

1. **Live edits are not in the model yet.** A text box being typed into holds
   its text in the widget; searching without flushing it finds the last saved
   version. The flush is the shell's — it owns the canvas — so it comes in as
   a callback rather than being reached for from here.
2. **Most pages are not in memory.** A workspace is a folder of small files
   loaded on demand, and a page nobody has opened this session is a stub with
   no text in it. Searching without loading finds nothing on those pages and
   says so with a straight face, which is the worst kind of wrong answer.

That second one is also the reason this is worth its own module rather than a
line in the panel: on a phone, pulling an entire notebook into memory to
answer a search is a decision someone will want to revisit, and it should be
in one place when they do.

Nothing here imports a widget.
"""

from __future__ import annotations

import time

from .text_search import SearchHit, search_notebook


class SearchController:
    """Text search across every page in the open notebook."""

    def __init__(self, workspace, before_search=None) -> None:
        self._workspace = workspace
        #: Called before each scan so the shell can flush what is on screen
        #: into the model. Without it, a search run while a text box is being
        #: typed into misses the words just typed.
        self._before_search = before_search or (lambda: None)
        #: Pages load_some has already tried, so one whose file is gone or
        #: unreadable (it never becomes loaded) cannot keep the slicer running.
        self._tried: set[str] = set()

    def search(
        self, query: str, *, limit: int = 60, ink=None, pdf=None, load: bool = True
    ) -> list[SearchHit]:
        """Every page matching *query*, in notebook order.

        An empty query is not "match everything" — it is the state the panel
        is in before anything is typed, and it matches nothing. *ink* and *pdf*
        are the lookups :func:`~.text_search.search_notebook` takes.

        ``load=False`` searches only what is already in memory: the panel
        loads stubs a slice at a time with :meth:`load_some` instead, because
        loading a whole notebook inside one keystroke froze the first search
        for most of a second.
        """
        notebook = self._workspace.notebook
        if not query or notebook is None:
            return []
        self._before_search()
        if load:
            self.load_every_page()
        return search_notebook(notebook.sections, query, limit=limit, ink=ink, pdf=pdf)

    def load_every_page(self) -> int:
        """Pull lazily-stored pages into memory. Returns how many were read.

        A stub has no text boxes on it, so a page nobody has opened this
        session cannot match anything until this has run.
        """
        path = self._workspace.path
        if not path:
            return 0
        loaded = 0
        for _, page in self._workspace.pages():
            if not page.is_loaded:
                page.load_content(path)
                loaded += 1
        return loaded

    def load_some(self, budget_s: float = 0.008) -> bool:
        """Load stubs until *budget_s* has passed. True while any are left.

        Always loads at least one page, so a page slower than the budget still
        gets through.
        """
        path = self._workspace.path
        if not path:
            return False
        deadline = time.perf_counter() + budget_s
        out_of_time = False
        for _, page in self._workspace.pages():
            if page.is_loaded or not page.file_path or page.uid in self._tried:
                continue
            if out_of_time:
                return True
            self._tried.add(page.uid)
            page.load_content(path)
            out_of_time = time.perf_counter() >= deadline
        return False

    def pdf_cards(self) -> list:
        """Every PDF page placed on a page that is in memory."""
        return [
            media
            for _, page in self._workspace.pages()
            for media in page.media_items
            if media.kind == "pdf"
        ]

    @staticmethod
    def match_span(text: str, query: str) -> tuple[int, int] | None:
        """Where *query* first appears in *text*, as (start, length), or None.

        The shell uses this to highlight the match inside the text box it
        scrolled to. It lives here rather than at that call site so it cannot
        drift from how :func:`~.text_search.search_notebook` matched in the
        first place — and it already had: the search strips the query before
        matching and the highlight did not, so searching " budget" with a
        leading space found the page and then highlighted nothing on it.
        """
        needle = query.strip().lower()
        if not needle:
            return None
        start = text.lower().find(needle)
        return None if start == -1 else (start, len(needle))
