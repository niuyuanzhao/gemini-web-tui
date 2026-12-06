"""Widgets of the Gemini web TUI: chat bubbles, sidebar rows and horizontally scrollable Markdown blocks."""

from __future__ import annotations

import time
from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Collapsible, Label, ListItem, Markdown, Static

from .gemini_strings import text


def make_markdown_class() -> type[Markdown]:
    """Return a Markdown subclass whose wide tables and code blocks scroll horizontally by keyboard.

    Tables: ``MarkdownTableContent`` squeezes content into the container in three places (CSS
    ``width: 1fr``, ``shrink = True`` in ``__init__`` and ``pre_layout`` resetting expand/shrink
    on every layout), so a wide table wraps every cell instead of overflowing. The content
    subclass disables shrinking but keeps ``expand`` so narrow tables still fill the width.
    Fences already overflow but are not focusable and have a zero-size scrollbar. Both block
    classes get focusability (only while there is something to scroll), arrow/page/home/end
    bindings and a visible horizontal scrollbar. The table and fence block classes are private
    Textual API; when they move, plain Markdown is returned instead of failing at import.
    """
    try:
        from textual.widgets._markdown import MarkdownFence, MarkdownTable, MarkdownTableContent
    except ImportError:
        return Markdown

    class _WideTableContent(MarkdownTableContent):
        DEFAULT_CSS = """
        _WideTableContent { width: auto; }
        """

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.shrink = False

        def pre_layout(self, layout: Any) -> None:
            super().pre_layout(layout)
            layout.shrink = False

    class _HScroll:
        # Not a DOMNode: each widget subclass must re-declare BINDINGS = _HScroll.BINDINGS because
        # Textual only merges bindings from DOMNode classes in the MRO.
        BINDINGS = [
            Binding("left", "scroll_left", text("binding.scroll_left")),
            Binding("right", "scroll_right", text("binding.scroll_right")),
            Binding("shift+left", "page_left", text("binding.page_left")),
            Binding("shift+right", "page_right", text("binding.page_right")),
            Binding("home", "scroll_home", text("binding.scroll_home")),
            Binding("end", "scroll_end", text("binding.scroll_end")),
        ]

        # A property (never a ``can_focus=`` class argument, which Widget.__init_subclass__ would
        # overwrite with a constant): only blocks that can actually scroll join the Tab order.
        @property
        def can_focus(self) -> bool:  # type: ignore[override]
            return self.max_scroll_x > 0  # type: ignore[attr-defined]

    class _ScrollTable(_HScroll, MarkdownTable):
        BINDINGS = _HScroll.BINDINGS
        DEFAULT_CSS = """
        _ScrollTable {
            width: 1fr;
            height: auto;
            margin-bottom: 1;
            overflow-x: auto;
            scrollbar-size-horizontal: 1;
            &:focus { background: $boost; }
        }
        """

        def compose(self) -> ComposeResult:
            headers, rows = self._get_headers_and_rows()
            self._headers = headers
            self._rows = rows
            yield _WideTableContent(headers, rows)

    class _ScrollFence(_HScroll, MarkdownFence):
        BINDINGS = _HScroll.BINDINGS
        DEFAULT_CSS = """
        _ScrollFence {
            overflow-x: auto;
            scrollbar-size-horizontal: 1;
            &:focus { background: $boost; }
        }
        """

    class _Markdown(Markdown):
        BLOCKS = {**Markdown.BLOCKS, "table_open": _ScrollTable, "fence": _ScrollFence, "code_block": _ScrollFence}

    return _Markdown


BubbleMarkdown = make_markdown_class()


def relative_time(timestamp: float, *, now: float | None = None) -> str:
    """Render the age of a unix timestamp as ``'3m'`` / ``'5h'`` / ``'2d'``; empty for a missing timestamp."""
    if not timestamp:
        return ""
    age = max(0.0, (time.time() if now is None else now) - timestamp)
    if age < 3600:
        return f"{int(age / 60)}m"
    if age < 86400:
        return f"{int(age / 3600)}h"
    return f"{int(age / 86400)}d"


class SidebarToggle(Static):
    """Top-bar sidebar switch: always visible regardless of focus, activated by its own click hook."""

    def on_click(self) -> None:
        """Toggle the sidebar through the application action."""
        self.app.action_toggle_sidebar()  # type: ignore[attr-defined]


class ChatRow(ListItem):
    """Two-line sidebar row for one web conversation; an empty ``cid`` is the "new chat" entry."""

    def __init__(self, cid: str, title: str, is_pinned: bool, timestamp: float) -> None:
        self.cid = cid
        self.title = title or text("row.untitled")
        self.is_pinned = is_pinned
        self.timestamp = timestamp
        if cid:
            age = relative_time(timestamp)
            second = text("row.age", age=age) if age else text("row.no_age")
            label = f"{text('row.pinned') if is_pinned else ''}{self.title}\n{second}"
        else:
            label = text("row.new_chat")
        super().__init__(Label(label, markup=True))


class Bubble(Vertical):
    """One chat message (role user, model or sys): a prefix label plus a plain or Markdown body.

    Streaming replies render as plain text and switch to Markdown once complete, so long
    replies are not re-parsed on every chunk. Model thoughts appear in a collapsible block
    above the body: expanded while streaming, collapsed once finalized or loaded from history.
    """

    _PREFIX = {"user": "bubble.user", "model": "bubble.model", "sys": "bubble.sys"}

    def __init__(self, role: str, body: str = "", markdown: bool = False, thoughts: str = "") -> None:
        super().__init__()
        self.role = role
        self.classes = f"bubble {role}"
        self.body_text = body
        self._thoughts = thoughts or ""
        self._body: Static | Markdown | None = None
        self._thought_box: Collapsible | None = None
        self._thought_body: Static | None = None
        self._finalized = markdown
        self._compose_md = markdown
        self._thoughts_collapsed = markdown

    def compose(self) -> ComposeResult:
        """Yield the prefix, the optional thoughts block and the body."""
        yield Label(text(self._PREFIX.get(self.role, "bubble.sys")), classes="bubble-prefix")
        if self.role == "model" and self._thoughts.strip():
            self._thought_body = Static(self._thoughts, markup=False, classes="thought-body")
            self._thought_box = Collapsible(self._thought_body, title=text("bubble.thoughts"),
                                            collapsed=self._thoughts_collapsed, classes="thought-box")
            yield self._thought_box
        if self._compose_md and self.body_text.strip():
            body: Static | Markdown = BubbleMarkdown(self.body_text, classes="bubble-body")
        else:
            body = Static(self.body_text or text("bubble.placeholder"), markup=False, classes="bubble-body")
        self._body = body
        yield body

    def set_text(self, body: str) -> None:
        """Replace the streamed body with the latest cumulative text."""
        self.body_text = body
        if isinstance(self._body, Static):
            self._body.update(body or text("bubble.placeholder"))

    def set_thoughts(self, thoughts: str) -> None:
        """Replace the thoughts text, mounting an expanded thoughts block before the body on first use."""
        if not (thoughts or "").strip():
            return
        self._thoughts = thoughts
        if self._thought_body is not None:
            self._thought_body.update(thoughts)
            return
        self._thought_body = Static(thoughts, markup=False, classes="thought-body")
        self._thought_box = Collapsible(self._thought_body, title=text("bubble.thoughts"), collapsed=False,
                                        classes="thought-box")
        if self._body is not None:
            self.mount(self._thought_box, before=self._body)
        else:
            self.mount(self._thought_box)

    def finalize_markdown(self) -> None:
        """Once a model reply completes: collapse thoughts and re-render the body as Markdown (once)."""
        if self._finalized or self.role != "model":
            return
        self._finalized = True
        self._thoughts_collapsed = True
        if self._thought_box is not None:
            self._thought_box.collapsed = True
        body = self.body_text.strip()
        if not body or not isinstance(self._body, Static):
            return
        old = self._body
        self._body = BubbleMarkdown(body, classes="bubble-body")
        self.mount(self._body)
        old.remove()
