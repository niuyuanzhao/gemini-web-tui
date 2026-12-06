"""Terminal client for the Gemini web app, synced with web history, run as ``python -m gemini_tui.gemini_tui``.

Backend: ``gemini_webapi`` with browser cookies (see ``gemini_auth``), so conversations are the
account's real web conversations in both directions:
  * ``client.list_chats()`` feeds the sidebar (``_fetch_recent_chats`` re-queries the server);
  * ``client.read_chat(cid)`` loads a conversation (turns newest first);
  * ``client.start_chat(metadata=[cid, rid, rcid])`` continues it at its true end;
  * ``chat.send_message_stream(prompt)`` streams cumulative ``ModelOutput.text``.

Layout: top bar (sidebar toggle, conversation name, quota, current model pinned right),
sidebar of conversations, chat thread, button bar, multi-line composer, two-row Footer.
Narrow or short terminals switch to a compact layout and auto-hide the sidebar until the
user toggles it explicitly.

Keys: Ctrl+S send (Enter inserts a newline), Ctrl+K sidebar (priority, also while typing),
Ctrl+R refresh (sidebar plus reset of the open conversation to its server state), Ctrl+E
revise the last prompt (fork from the turn before it), Ctrl+G cycle model x extended
thinking (remembered in ``model.txt``), Ctrl+D delete the open conversation from the account
(press twice), Ctrl+Q quit. Ctrl+D and Ctrl+Q are keyboard-only, never Footer touch targets.
New conversation = the first sidebar row. Wide tables and code blocks scroll horizontally
when focused (arrows, Shift+arrows for a page, Home/End).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Footer, Label, ListView, Static, TextArea

from mpcore.fs import write_file_locked
from mpcore.plugin_manifest import build_wrapper_manifest

from .gemini_auth import GeminiAuthFailure, debug_log, make_client, pop_warnings, state_dir
from .gemini_strings import text
from .gemini_widgets import Bubble, ChatRow, SidebarToggle

try:
    from gemini_webapi import constants as _gw_constants
    _DEFAULT_METADATA_AT_IMPORT: list[Any] | None = list(_gw_constants.DEFAULT_METADATA)
except (ImportError, AttributeError, TypeError):
    _DEFAULT_METADATA_AT_IMPORT = None

# Cached turn: (role, text, is_markdown, anchor_before_this_user_turn, thoughts).
Turn = tuple[str, str, bool, list[Any] | None, str]


def default_model_file() -> Path:
    """Return the remembered-model state file inside the TUI state directory."""
    return state_dir() / "model.txt"


def load_saved_model(path: Path) -> tuple[str | None, bool]:
    """Read ``<model_id hex>[ think]``; missing, empty or unreadable -> ``(None, False)``."""
    try:
        parts = path.read_text(encoding="utf-8").strip().split()
    except (OSError, UnicodeDecodeError):
        return None, False
    if not parts:
        return None, False
    return parts[0] or None, "think" in parts[1:]


def save_model(path: Path, model_id: str | None, think: bool = False) -> None:
    """Atomically persist the remembered ``(model_id, think)`` pair (0600); raises OSError on failure."""
    line = (model_id or "") + (" think" if model_id and think else "")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_file_locked(path, (line + "\n").encode("utf-8"), mode="atomic", file_mode=0o600)


def model_label(model: Any) -> str:
    """Display name of an AvailableModel: ``model_name`` when present, else ``display_name``."""
    return getattr(model, "model_name", None) or getattr(model, "display_name", None) or "?"


class GeminiApp(App):
    """Gemini web conversations in a Textual three-pane layout."""

    ENABLE_COMMAND_PALETTE = False
    # LIST_CHATS is capped at 100 conversations upstream regardless of this value.
    _RECENT_LIMIT = int(os.environ.get("GEMINI_RECENT_LIMIT", "200"))
    # Streamed text is cumulative: repaint at most every _STREAM_FLUSH_S seconds.
    _STREAM_FLUSH_S = float(os.environ.get("GEMINI_STREAM_FLUSH", "0.1"))
    # Manual refresh first probes this many head rows and skips the rebuild when unchanged.
    _REFRESH_PROBE = int(os.environ.get("GEMINI_REFRESH_PROBE", "8"))
    _COMPACT_W = 60
    _COMPACT_H = 26

    CSS = """
    Screen { layers: base; }
    #topbar { height: 1; background: $primary; color: $text; }
    #topbar-menu { width: 4; padding: 0 1; background: $accent; color: $text; text-style: bold; }
    #topbar-sub { padding: 0 1; color: $text-muted; }
    #topbar-spacer { width: 1fr; }
    #topbar-quota { padding: 0 1; color: $text-muted; }
    #topbar-model { padding: 0 1; color: $text; text-style: bold; }
    #sidebar { width: 28%; min-width: 16; max-width: 38; border-right: solid $primary; }
    #sidebar ListView { height: 1fr; overflow-y: auto; }
    ChatRow { height: 2; padding: 0 1; }
    ChatRow Label { height: 2; }
    ChatRow.--highlight { background: $accent 30%; }
    #chatpane { width: 1fr; }
    #thread { height: 1fr; padding: 0 1; }
    #buttonbar { height: 2; padding: 0 1; }
    #buttonbar Button { height: 2; min-width: 8; margin: 0 1 0 0; border: none; }
    #btnbar-spacer { width: 1fr; height: 2; }
    #btn-send { margin: 0; }
    #composer { height: auto; max-height: 12; border-top: solid $primary; }
    #composer TextArea { width: 1fr; height: auto; max-height: 10; }
    .bubble { height: auto; margin: 1 0; padding: 0 1; }
    .bubble .bubble-prefix { text-style: bold; color: $text-muted; }
    .bubble .bubble-body { height: auto; }
    .bubble.user  { background: $boost; }
    .bubble.user  .bubble-prefix  { color: $accent; }
    .bubble.model .bubble-prefix  { color: $success; }
    .bubble.sys   { color: $text-muted; text-style: italic; }
    .bubble Markdown { margin: 0; height: auto; }
    .bubble MarkdownBlock { margin: 0; }
    /* Textual gives only MarkdownH3 `width: auto`, so long H3 titles overflow; App CSS wins over block CSS. */
    .bubble MarkdownH3 { width: 1fr; }
    .bubble .thought-box { height: auto; margin: 0 0 1 0; }
    .bubble .thought-box CollapsibleTitle { color: $text-muted; text-style: italic; }
    .bubble .thought-body { color: $text-muted; padding: 0 1; }
    #status { height: 1; color: $text-muted; padding: 0 1; }
    Footer { height: 2; }
    Footer FooterKey { height: 2; content-align: left middle; }
    .-compact #buttonbar { display: none; }
    .-compact .bubble { margin: 0 0 1 0; }
    .-compact #composer TextArea { max-height: 5; }
    """

    # Footer order = binding order, truncated on narrow screens: touch-critical keys first.
    # ctrl+k is priority because the focused TextArea binds ctrl+k to delete-to-end-of-line.
    # ctrl+q and ctrl+d are show=False: destructive keys never become Footer touch targets
    # (an inherited ctrl+q also keeps App's leftmost Footer slot, where scroll-left sits).
    BINDINGS = [
        Binding("ctrl+s", "send", text("binding.send"), priority=True),
        Binding("ctrl+k", "toggle_sidebar", text("binding.sidebar"), priority=True),
        Binding("ctrl+r", "refresh_chats", text("binding.refresh")),
        Binding("ctrl+e", "revise_last", text("binding.revise")),
        Binding("ctrl+g", "cycle_model", text("binding.model")),
        Binding("ctrl+q", "quit", text("binding.quit"), priority=True, show=False),
        Binding("ctrl+d", "delete_chat", text("binding.delete"), show=False),
    ]

    def __init__(
        self, *, client_factory: Callable[[], Awaitable[Any]] | None = None, model_file: Path | None = None,
    ) -> None:
        super().__init__()
        self._client_factory = client_factory or make_client
        self._model_file = model_file or default_model_file()
        self.client: Any = None
        self.chat: Any = None
        self.current_cid: str | None = None
        self.sending = False
        self.model, self.think = load_saved_model(self._model_file)
        self._sidebar_pinned: bool | None = None
        self._chat_infos: list[Any] = []
        self._suppress_select = False
        self._is_new_conversation = False
        # The in-memory conversation cache is the only display source: a conversation is read from
        # the server once, later switches re-render from here (a just-sent turn can make the server
        # return a truncated history).
        self._conv_turns: dict[str, list[Turn]] = {}
        self._conv_chat: dict[str, Any] = {}
        self._pending_new_user: tuple[str, list[Any]] | None = None
        self._pending_delete: str | None = None
        self._upstream_warned: set[str] = set()

    # ---------- layout ----------
    def compose(self) -> ComposeResult:
        """Build the top bar, sidebar, thread, status, button bar, composer and Footer."""
        with Horizontal(id="topbar"):
            yield SidebarToggle(text("topbar.menu"), id="topbar-menu")
            yield Label("", id="topbar-sub")
            yield Static("", id="topbar-spacer")
            yield Label("", id="topbar-quota")
            yield Label("", id="topbar-model")
        with Horizontal():
            with Vertical(id="sidebar"):
                yield Label(text("sidebar.title"), id="sidebar-title")
                yield ListView(id="chatlist")
            with Vertical(id="chatpane"):
                yield VerticalScroll(id="thread")
                yield Static("", id="status")
                with Horizontal(id="buttonbar"):
                    yield Button(text("button.sidebar"), id="btn-sidebar")
                    yield Button(text("button.revise"), id="btn-revise")
                    yield Button(text("button.model"), id="btn-model")
                    yield Button(text("button.refresh"), id="btn-refresh")
                    yield Static("", id="btnbar-spacer")
                    yield Button(text("button.send"), id="btn-send", variant="primary")
                with Vertical(id="composer"):
                    composer = TextArea(id="input", soft_wrap=True)
                    composer.show_line_numbers = False
                    yield composer
        yield Footer()

    async def on_mount(self) -> None:
        """Apply the responsive layout, show the remembered model and start connecting."""
        self.title = text("app.title")
        self._apply_compact()
        self._set_subtitle(text("subtitle.connecting"))
        self._update_model_label()
        self._set_status(text("status.connecting"))
        self.connect()

    # ---------- connection and sidebar ----------
    @work(exclusive=True, group="connect")
    async def connect(self) -> None:
        """Authenticate, reconcile the remembered model, load the sidebar and show the welcome notice."""
        try:
            self.client = await self._client_factory()
        except GeminiAuthFailure as exc:
            self._add_bubble("sys", str(exc))
            self._set_status(text("status.auth_failed"))
            self._set_subtitle(text("subtitle.offline"))
            return
        except Exception as exc:
            self._add_bubble("sys", text("notice.connect_failed", kind=type(exc).__name__, error=exc))
            self._set_status(text("status.connect_failed"))
            self._set_subtitle(text("subtitle.offline"))
            return
        self._set_subtitle(text("subtitle.connected"))
        for warning in pop_warnings():
            self._add_bubble("sys", warning)
        self._reconcile_saved_model()
        self._ensure_concrete_model()
        self._update_model_label()
        self._update_quota_label()
        await self._reload_sidebar(refresh=True)
        self._add_bubble("sys", text("notice.welcome"))
        self._show_models()
        self._set_status(text("status.ready"))
        self.query_one("#input", TextArea).focus()

    def _available_models(self) -> list[Any]:
        models = self.client.list_models() if self.client else None
        return [m for m in (models or []) if getattr(m, "is_available", True)]

    def _show_models(self) -> None:
        available = self._available_models()
        if not available:
            self._add_bubble("sys", text("notice.no_model_list"))
            return
        lines = [text("notice.model_list")]
        for m in available:
            key = "notice.model_current" if m.model_id == self.model else "notice.model_other"
            lines.append(text(key, label=model_label(m)))
        self._add_bubble("sys", "\n".join(lines))

    def _reconcile_saved_model(self) -> None:
        if not self.model:
            return
        ids = [m.model_id for m in self._available_models()]
        if ids and self.model not in ids:
            self._add_bubble("sys", text("notice.model_dropped", model_id=self.model[:12]))
            self.model = None

    def _ensure_concrete_model(self) -> None:
        if self.model:
            return
        available = self._available_models()
        if available:
            self.model = available[0].model_id
            self._persist_model()

    def _persist_model(self) -> None:
        try:
            save_model(self._model_file, self.model, self.think)
        except OSError as exc:
            self.notify(text("status.model_save_failed", error=exc), severity="warning")

    async def _reload_sidebar(self, refresh: bool = False) -> None:
        if refresh and self.client is not None:
            if not hasattr(self.client, "_fetch_recent_chats"):
                self._upstream_gone("GeminiClient._fetch_recent_chats", text("upstream.effect_recent"))
            else:
                try:
                    await self.client._fetch_recent_chats(recent=self._RECENT_LIMIT)
                except Exception as exc:
                    debug_log(f"_fetch_recent_chats failed: {type(exc).__name__}: {exc}")
        self._suppress_select = True
        try:
            listview = self.query_one("#chatlist", ListView)
            await listview.clear()
            await listview.append(ChatRow("", "", False, 0.0))
            self._chat_infos = []
            infos = list(self.client.list_chats() or []) if self.client else []
            if self.current_cid and not any(c.cid == self.current_cid for c in infos):
                infos.insert(0, self._local_chat_info(self.current_cid))
            for info in infos:
                self._chat_infos.append(info)
                await listview.append(ChatRow(info.cid, info.title, info.is_pinned, info.timestamp))
            if self.current_cid:
                for i, info in enumerate(self._chat_infos):
                    if info.cid == self.current_cid:
                        listview.index = i + 1
                        listview.scroll_to_widget(listview.children[i + 1], animate=False)
                        break
            count = len(self._chat_infos)
            title = text("sidebar.title_capped") if count >= 100 else text("sidebar.title_count", count=count)
            self.query_one("#sidebar-title", Label).update(title)
            if not infos:
                self._set_status(text("status.no_chats"))
        finally:
            self._suppress_select = False

    def _local_chat_info(self, cid: str) -> Any:
        from gemini_webapi.types.chatinfo import ChatInfo

        title = text("row.local_title", cid=cid[:8])
        for role, body, *_rest in self._conv_turns.get(cid) or []:
            if role == "user" and body.strip():
                title = body.strip().splitlines()[0][:24]
                break
        return ChatInfo(cid=cid, title=title, is_pinned=False, timestamp=0.0)

    # ---------- selecting and loading conversations ----------
    @on(ListView.Selected, "#chatlist")
    async def on_chat_selected(self, event: ListView.Selected) -> None:
        """Open the selected conversation, or start a new one from the first row; ignored while busy."""
        row = event.item
        if self._suppress_select or self.sending or not isinstance(row, ChatRow):
            return
        if not row.cid:
            await self.action_new_chat()
            return
        if row.cid == self.current_cid:
            return
        await self._open_existing(row.cid, row.title)

    async def _open_existing(self, cid: str, title: str) -> None:
        if self.sending:
            return
        self._pending_delete = None
        self.current_cid = cid
        self._set_subtitle(title[:40])
        if cid in self._conv_turns:
            self.chat = self._conv_chat.get(cid) or self._start_chat(metadata=[cid], model=self._model_for_chat())
            self._render_conversation(cid)
            self._set_status(text("status.ready_chat"))
            self.query_one("#input", TextArea).focus()
            return
        self._clear_thread()
        self._set_status(text("status.loading_history"))
        self.load_history(cid)

    def _render_conversation(self, cid: str) -> None:
        self._clear_thread()
        for role, body, is_md, _anchor, thoughts in self._conv_turns.get(cid, []):
            self._render_bubble(role, body, markdown=is_md, thoughts=thoughts)

    def _adopt_history(self, cid: str, history: Any) -> int:
        if history is None:
            cache, anchor = [], [cid]
        else:
            cache, anchor = self._history_to_cache(cid, history)
        self.chat = self._start_chat(metadata=anchor, model=self._model_for_chat())
        self._conv_turns[cid] = cache
        self._conv_chat[cid] = self.chat
        self._render_conversation(cid)
        return len(cache)

    @work(exclusive=True, group="history")
    async def load_history(self, cid: str) -> None:
        """Read a conversation once from the server, cache it and continue it at its true end."""
        try:
            history = await self.client.read_chat(cid, limit=50)
        except Exception as exc:
            self._add_bubble("sys", text("notice.history_failed", kind=type(exc).__name__, error=exc))
            self._set_status(text("status.ready"))
            return
        self._adopt_history(cid, history)
        self._set_status(text("status.ready_chat"))
        self.query_one("#input", TextArea).focus()

    @staticmethod
    def _turn_anchor(cid: str, output: Any) -> list[Any] | None:
        if output is None:
            return None
        meta = list(getattr(output, "metadata", None) or [])
        rcid = getattr(output, "rcid", None)
        if len(meta) < 2 or not rcid:
            return None
        return [meta[0] or cid, meta[1], rcid]

    def _history_to_cache(self, cid: str, history: Any) -> tuple[list[Turn], list[Any]]:
        """Convert a ChatHistory into cached turns plus the conversation's end anchor.

        Each user turn stores the anchor *before* it (the end of the nearest preceding model
        turn, or the explicit root ``[cid, "", ""]``) so revising forks from the right place;
        the root needs explicit empty rid/rcid because the metadata setter skips ``None`` slots.
        """
        turns = list(reversed(history.turns)) if getattr(history, "turns", None) else []
        cache: list[Turn] = []
        previous: list[Any] = [cid, "", ""]
        end: list[Any] = [cid, "", ""]
        for turn in turns:
            output = getattr(turn, "model_output", None)
            if turn.role != "user":
                thoughts = (getattr(output, "thoughts", "") or "") if output is not None else ""
                cache.append(("model", turn.text, True, None, thoughts))
                anchor = self._turn_anchor(cid, output)
                if anchor is not None:
                    previous = end = anchor
            else:
                cache.append(("user", turn.text, False, list(previous), ""))
        return cache, end

    @work(exclusive=True, group="history")
    async def reset_current_chat(self) -> None:
        """Discard local revise/fork state and rebuild the open conversation from the server."""
        cid = self.current_cid
        if not cid or self.client is None:
            return
        self._set_status(text("status.resetting"))
        try:
            history = await self.client.read_chat(cid, limit=50)
        except Exception as exc:
            self._set_status(text("status.reset_failed", kind=type(exc).__name__, error=exc))
            return
        count = self._adopt_history(cid, history)
        if history is None:
            self._set_status(text("status.reset_empty"))
            return
        self._pending_new_user = None
        self.query_one("#input", TextArea).clear()
        self._set_status(text("status.reset_done", count=count))

    # ---------- button bar ----------
    @on(Button.Pressed, "#btn-send")
    async def _btn_send(self) -> None:
        await self.action_send()

    @on(Button.Pressed, "#btn-revise")
    async def _btn_revise(self) -> None:
        await self.action_revise_last()

    @on(Button.Pressed, "#btn-model")
    async def _btn_model(self) -> None:
        await self.action_cycle_model()

    @on(Button.Pressed, "#btn-refresh")
    async def _btn_refresh(self) -> None:
        await self.action_refresh_chats()

    @on(Button.Pressed, "#btn-sidebar")
    def _btn_sidebar(self) -> None:
        self.action_toggle_sidebar()

    # ---------- sending ----------
    async def action_send(self) -> None:
        """Send the composer text (Ctrl+S or the send button)."""
        composer = self.query_one("#input", TextArea)
        prompt = composer.text.strip()
        if not prompt:
            self._set_status(text("status.input_empty"))
            return
        if self.sending:
            self._set_status(text("status.busy"))
            return
        composer.clear()
        await self._send(prompt)

    async def _send(self, prompt: str) -> None:
        self._pending_delete = None
        if self.client is None:
            self._set_status(text("status.offline_send"))
            return
        if self.chat is None:
            self.chat = self._start_chat(model=self._model_for_chat())
        # Only the first message of a brand-new conversation claims its cid and reloads the sidebar;
        # an existing conversation keeps its sidebar identity even if the library revises the cid.
        self._is_new_conversation = not self.current_cid
        anchor = list(self.chat.metadata)
        self._render_bubble("user", prompt)
        if self.current_cid:
            self._conv_turns.setdefault(self.current_cid, []).append(("user", prompt, False, anchor, ""))
        else:
            self._pending_new_user = (prompt, anchor)
        self.sending = True
        self._set_status(text("status.streaming"))
        self.stream_reply(prompt, self._render_bubble("model", ""))

    @work(exclusive=True, group="send")
    async def stream_reply(self, prompt: str, bubble: Bubble) -> None:
        """Stream one reply with throttled repaints, then finalize, cache and refresh quota."""
        got_any, thoughts_text, latest_text, pending, last_flush = False, "", "", False, 0.0

        def flush() -> None:
            nonlocal pending
            if thoughts_text:
                bubble.set_thoughts(thoughts_text)
            if latest_text:
                bubble.set_text(latest_text)
            self._scroll_thread()
            pending = False

        try:
            async for output in self.chat.send_message_stream(prompt, extended_thinking=self.think):
                thoughts = getattr(output, "thoughts", None)
                if thoughts:
                    thoughts_text, pending = thoughts, True
                body = output.text or ""
                if body:
                    got_any, latest_text, pending = True, body, True
                now = time.monotonic()
                if pending and now - last_flush >= self._STREAM_FLUSH_S:
                    flush()
                    last_flush = now
            if pending:
                flush()
            if not got_any:
                final = getattr(self.chat, "last_output", None)
                bubble.set_text(final.text if final and final.text else text("bubble.empty_reply"))
                if final is not None and getattr(final, "thoughts", None):
                    thoughts_text = final.thoughts
                    bubble.set_thoughts(final.thoughts)
        except Exception as exc:
            base = latest_text or bubble.body_text
            bubble.set_text((base + "\n\n" if base else "") + text("bubble.interrupted", kind=type(exc).__name__, error=exc))
        finally:
            self.sending = False
            bubble.finalize_markdown()
            self._scroll_thread()
            await self._record_reply(bubble.body_text, thoughts_text)
            self._update_quota_label()
            self._set_status(text("status.ready"))

    async def _record_reply(self, reply: str, thoughts: str) -> None:
        if self._is_new_conversation:
            self._is_new_conversation = False
            new_cid = getattr(self.chat, "cid", None)
            if new_cid:
                self.current_cid = new_cid
                turns = self._conv_turns.setdefault(new_cid, [])
                if self._pending_new_user:
                    turns.append(("user", self._pending_new_user[0], False, self._pending_new_user[1], ""))
                    self._pending_new_user = None
                turns.append(("model", reply, True, None, thoughts))
                self._conv_chat[new_cid] = self.chat
                await self._reload_sidebar(refresh=True)
        elif self.current_cid:
            self._conv_turns.setdefault(self.current_cid, []).append(("model", reply, True, None, thoughts))
            self._conv_chat[self.current_cid] = self.chat

    # ---------- layout actions ----------
    def _apply_compact(self) -> None:
        compact = self.size.width < self._COMPACT_W or self.size.height < self._COMPACT_H
        self.screen.set_class(compact, "-compact")
        if self._sidebar_pinned is None:
            self._show_sidebar(not compact)

    def _show_sidebar(self, show: bool) -> None:
        for sidebar in self.query("#sidebar"):
            sidebar.display = show

    def on_resize(self, event: Any) -> None:
        """Re-evaluate the compact layout (an explicit sidebar choice survives resizes)."""
        self._apply_compact()

    def action_toggle_sidebar(self) -> None:
        """Show or hide the sidebar and remember the explicit choice over the automatic layout."""
        sidebars = list(self.query("#sidebar"))
        if not sidebars:
            return
        self._sidebar_pinned = not sidebars[0].display
        sidebars[0].display = self._sidebar_pinned
        self._set_status(text("status.sidebar_shown") if self._sidebar_pinned else text("status.sidebar_hidden"))

    async def action_new_chat(self) -> None:
        """Start a brand-new conversation (the first sidebar row)."""
        if self.sending:
            return
        self._pending_delete = None
        self.chat = None
        self.current_cid = None
        self._set_subtitle(text("subtitle.new_chat"))
        self._clear_thread()
        self._pending_new_user = None
        self._add_bubble("sys", text("notice.new_chat"))
        self._set_status(text("status.ready"))
        self.query_one("#input", TextArea).focus()

    async def action_revise_last(self) -> None:
        """Pull the last prompt back into the composer, drop that turn and rewind the anchor to fork."""
        if self.sending:
            self._set_status(text("status.busy_revise"))
            return
        cid = self.current_cid
        turns = self._conv_turns.get(cid) if cid else None
        index = next((i for i in range(len(turns) - 1, -1, -1) if turns[i][0] == "user"), None) if turns else None
        if not cid or index is None:
            self._set_status(text("status.nothing_to_revise"))
            return
        prompt, anchor = turns[index][1], turns[index][3]
        del turns[index:]
        if anchor and self.chat is not None:
            self.chat.metadata = list(anchor)
        self._render_conversation(cid)
        composer = self.query_one("#input", TextArea)
        composer.load_text(prompt)
        composer.focus()
        self._set_status(text("status.revised"))

    @staticmethod
    def _sidebar_signature(infos: Any, k: int) -> list[tuple[Any, Any, Any]]:
        # Timestamps are excluded: relative ages change constantly and would defeat the skip.
        return [(c.cid, c.title, c.is_pinned) for c in list(infos)[:k]]

    async def action_refresh_chats(self) -> None:
        """Reconnect when offline; else probe the sidebar head, rebuild only on change, reset the open chat."""
        if self.client is None:
            self._set_status(text("status.reconnecting"))
            self.connect()
            return
        if self.sending:
            self._set_status(text("status.busy_refresh"))
            return
        skipped = False
        k = self._REFRESH_PROBE
        if not hasattr(self.client, "_fetch_recent_chats"):
            self._upstream_gone("GeminiClient._fetch_recent_chats", text("upstream.effect_recent"))
        else:
            try:
                await self.client._fetch_recent_chats(recent=k)
                probe = self._sidebar_signature(self.client.list_chats() or [], k)
                skipped = bool(probe) and probe == self._sidebar_signature(self._chat_infos, k)
            except Exception as exc:
                debug_log(f"refresh probe failed: {type(exc).__name__}: {exc}")
        if not skipped:
            await self._reload_sidebar(refresh=True)
        if self.current_cid:
            self.reset_current_chat()
        else:
            self._set_status(text("status.refresh_skipped") if skipped else text("status.refreshed"))

    async def action_delete_chat(self) -> None:
        """Delete the open conversation from the Google account after a second Ctrl+D."""
        if self.sending or not self.current_cid or self.client is None:
            self._set_status(text("status.nothing_to_delete"))
            return
        cid = self.current_cid
        name = (self.sub_title or cid)[:40]
        if self._pending_delete != cid:
            self._pending_delete = cid
            self._set_status(text("status.delete_confirm", name=name))
            return
        self._pending_delete = None
        try:
            await self.client.delete_chat(cid)
        except Exception as exc:
            self._set_status(text("status.delete_failed", kind=type(exc).__name__, error=exc))
            return
        self._conv_turns.pop(cid, None)
        self._conv_chat.pop(cid, None)
        self._add_bubble("sys", text("notice.deleted", name=name))
        await self.action_new_chat()
        # The refresh probe may have truncated the library's cached list; always refetch in full here.
        await self._reload_sidebar(refresh=True)

    async def action_cycle_model(self) -> None:
        """Cycle (model, standard/extended thinking) over the account's available models and remember it."""
        available = self._available_models()
        if not available:
            self._set_status(text("status.no_models"))
            return
        labels = {m.model_id: model_label(m) for m in available}
        combos = [(m.model_id, think) for m in available for think in (False, True)]
        try:
            following = combos[(combos.index((self.model, self.think)) + 1) % len(combos)]
        except ValueError:
            following = combos[0]
        self.model, self.think = following
        self._persist_model()
        self._update_model_label()
        # ChatSession carries its own model; without this the open conversation keeps the old one.
        if self.chat is not None:
            self.chat.model = self._model_for_chat()
        self._set_status(text("status.model_switched", label=labels[self.model],
                              think=text("model.think_suffix") if self.think else "", count=len(combos)))

    # ---------- helpers ----------
    def _render_bubble(self, role: str, body: str, markdown: bool = False, thoughts: str = "") -> Bubble:
        bubble = Bubble(role, body, markdown=markdown, thoughts=thoughts)
        self.query_one("#thread", VerticalScroll).mount(bubble)
        self._scroll_thread()
        return bubble

    def _add_bubble(self, role: str, body: str) -> Bubble:
        return self._render_bubble(role, body)

    def _clear_thread(self) -> None:
        debug_log(f"_clear_thread sending={self.sending} current_cid={self.current_cid!r}")
        for child in list(self.query_one("#thread", VerticalScroll).children):
            child.remove()

    def _scroll_thread(self) -> None:
        self.query_one("#thread", VerticalScroll).scroll_end(animate=False)

    def _set_status(self, message: str) -> None:
        self.query_one("#status", Static).update(message)

    def _set_subtitle(self, message: str) -> None:
        self.sub_title = message
        for label in self.query("#topbar-sub"):
            label.update(message or "")

    def _model_display(self) -> str:
        suffix = text("model.think_suffix") if self.think else ""
        model = self._resolve_model()
        if model is not None:
            name = model_label(model)
            return name.removeprefix("gemini-") + suffix
        return (self.model[:12] + "…" + suffix) if self.model else text("topbar.model_unset")

    def _resolve_model(self) -> Any:
        if not self.model or not self.client:
            return None
        if not hasattr(self.client, "_model_registry"):
            self._upstream_gone("GeminiClient._model_registry", text("upstream.effect_registry"))
            return None
        return (self.client._model_registry or {}).get(self.model)

    def _model_for_chat(self) -> Any:
        return self._resolve_model() or "unspecified"

    def _start_chat(self, **kwargs: Any) -> Any:
        """Start a ChatSession that owns a private metadata list and leave the library default pristine.

        Carried upstream workaround: gemini_webapi releases before 2.1 aliased every session's
        metadata to the module-level ``DEFAULT_METADATA`` list and mutated it in place, so
        revise/resend anchors leaked across sessions. Remove once the minimum supported
        gemini_webapi copies ``DEFAULT_METADATA`` per session (2.1.1 already does).
        """
        chat = self.client.start_chat(**kwargs)
        if hasattr(type(chat), "_ChatSession__metadata"):
            object.__setattr__(chat, "_ChatSession__metadata", list(chat.metadata))
        else:
            self._upstream_gone("ChatSession._ChatSession__metadata", text("upstream.effect_metadata"))
        try:
            from gemini_webapi import constants
        except ImportError:
            constants = None
        if isinstance(getattr(constants, "DEFAULT_METADATA", None), list) and _DEFAULT_METADATA_AT_IMPORT is not None:
            constants.DEFAULT_METADATA[:] = _DEFAULT_METADATA_AT_IMPORT
        else:
            self._upstream_gone("gemini_webapi.constants.DEFAULT_METADATA", text("upstream.effect_default"))
        return chat

    def _upstream_gone(self, name: str, effect: str) -> None:
        if name in self._upstream_warned:
            return
        self._upstream_warned.add(name)
        debug_log(f"upstream private API missing: {name} ({effect})")
        self.notify(text("upstream.missing", name=name, effect=effect), title=text("upstream.title"),
                    severity="error", timeout=20)

    def _quota_text(self) -> str:
        if self.client is None:
            return ""
        usage = getattr(self.client, "usage_info", None) or {}
        if not isinstance(usage, dict):
            return ""
        window = usage.get("current_5h") or {}
        weekly = usage.get("weekly") or {}
        bits = []
        if isinstance(window, dict) and window.get("remaining_credits") is not None:
            bits.append(text("topbar.quota_5h", remaining=window["remaining_credits"]))
        if isinstance(weekly, dict) and weekly.get("usage_percentage") is not None:
            bits.append(text("topbar.quota_week", percent=weekly["usage_percentage"]))
        return " · ".join(bits)

    def _update_quota_label(self) -> None:
        for label in self.query("#topbar-quota"):
            label.update(self._quota_text())

    def _update_model_label(self) -> None:
        for label in self.query("#topbar-model"):
            label.update(text("topbar.model", name=self._model_display()))


def dependency_problem() -> str | None:
    """Return a diagnostic when the cookie backend is missing or too old (2.1.1+ provides AccountStatus)."""
    try:
        import browser_cookie3  # noqa: F401
        from gemini_webapi.constants import AccountStatus  # noqa: F401
    except ImportError as exc:
        from importlib import metadata

        try:
            installed = metadata.version("gemini-webapi")
        except metadata.PackageNotFoundError:
            installed = "not installed"
        return (f"Gemini TUI dependencies are incomplete ({type(exc).__name__}: {exc}); "
                f"gemini-webapi[browser]>=2.1.1 is required, installed: {installed}.")
    return None


_MANIFEST_COMMANDS: tuple[dict[str, Any], ...] = (
    {
        "name": "gemini-tui",
        "entrypoint": "gemini_tui.gemini_tui:cli_main",
        "usage": "gemini-tui [--wrapper-manifest]",
    },
)


_MANIFEST_REQUIRES: dict[str, list[str]] = {
    "python": ["gemini-web-tui>=0.1.0", "gemini-webapi[browser]>=2.1.1", "textual"],
    "python_overrides": ["pydantic>=2.13,<3", "orjson>=3.12,<4"],
    "python_checks": [
        "from gemini_webapi.constants import AccountStatus",
        "import browser_cookie3",
        "import textual",
        "from textual.widgets._markdown import MarkdownTable, MarkdownTableContent",
    ],
}

_MANIFEST_WRAPPER_COMMANDS: dict[str, dict[str, Any]] = {
    "gemini-tui": {
        "argv": ["gemini-tui"],
        "when_installed": "gemini-tui",
        "description": "Terminal client for the Gemini web app",
    }
}

_MANIFEST_SPEC: dict[str, Any] = {
    "name": "gemini-tui",
    "package": "gemini_tui.gemini_tui",
    "description": "Terminal client for the Gemini web app synced with web history using browser cookies.",
    "binary": "gemini-tui",
    "module": "gemini_tui.gemini_tui",
    "cli_commands": _MANIFEST_COMMANDS,
    "phases": (),
    "wrapper_commands": _MANIFEST_WRAPPER_COMMANDS,
    "requires": _MANIFEST_REQUIRES,
}


def wrapper_manifest() -> dict[str, Any]:
    """Return Gemini Web TUI's declarative standalone wrapper manifest (pure data, no I/O)."""
    return build_wrapper_manifest(**_MANIFEST_SPEC)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the TUI (or print `--wrapper-manifest`); exit 1 when dependencies are missing, 130 on Ctrl+C."""
    parser = argparse.ArgumentParser(prog="gemini_tui.gemini_tui", description="Terminal client for the Gemini web app.")
    parser.add_argument("--wrapper-manifest", action="store_true", help="Print the wrapper manifest JSON and exit.")
    args = parser.parse_args(list(argv) if argv is not None else [])
    if args.wrapper_manifest:
        print(json.dumps(wrapper_manifest(), ensure_ascii=False, indent=2), flush=True)
        return 0
    problem = dependency_problem()
    if problem:
        print(problem, file=sys.stderr)
        return 1
    # Inherited COLUMNS/LINES would pin the terminal size at launch (they take precedence over ioctl).
    os.environ.pop("COLUMNS", None)
    os.environ.pop("LINES", None)
    try:
        GeminiApp().run()
    except KeyboardInterrupt:
        return 130
    return 0


def cli_main(argv: Sequence[str] | None = None) -> int:
    """Console-script entrypoint forwarding ``sys.argv[1:]`` to :func:`main`."""
    return main(sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(cli_main())
