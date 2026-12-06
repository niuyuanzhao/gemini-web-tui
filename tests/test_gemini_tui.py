"""Gemini web TUI under Textual's ``App.run_test()`` against a fake gemini_webapi client.

The fake client serves ChatInfo rows, histories and scripted streams; its chat sessions are
real ``gemini_webapi.ChatSession`` subclasses so metadata/anchor semantics are the library's.
No network, cookies, browser or real state directory is touched.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from gemini_webapi import ChatSession
from gemini_webapi.types.chatinfo import ChatInfo
from textual.widgets import Label, ListView, Markdown, TextArea
from textual.widgets._footer import FooterKey
from textual.widgets._markdown import MarkdownFence, MarkdownTable, MarkdownTableCellContents, MarkdownTableContent

from gemini_tui import gemini_tui, gemini_widgets
from gemini_tui.gemini_auth import GeminiAuthFailure
from gemini_tui.gemini_tui import GeminiApp, load_saved_model, save_model
from gemini_tui.gemini_widgets import ChatRow

WIDE = """\
下面是一张宽表:

| 型号 | 上下文窗口 | 输入价格 | 输出价格 | 支持图片 | 备注说明 |
|---|---|---|---|---|---|
| gemini-3-pro | 1,048,576 | $1.25 / 1M | $10.00 / 1M | 是 | 旗舰,长上下文 |
| gemini-3-flash | 1,048,576 | $0.30 / 1M | $2.50 / 1M | 是 | 快而便宜 |

后面这段正文应该照常按窗格宽折行。
"""
NARROW = "| 档 | 值 |\n|---|---|\n| low | 1 |\n| high | 2 |\n"
LONG_FENCE = ("```python\ndef compute(alpha, beta, gamma, delta):  # a deliberately long line well past a phone width"
              " to prove horizontal scrolling works\n    return alpha\n```\n")
LONG_HEAD = "### 三级标题也来一条同样很长很长很长很长很长很长很长很长很长的看看它折不折行\n\n正文。\n"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for key in ("GEMINI_1PSID", "GEMINI_1PSIDTS", "GEMINI_DEBUG"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GEMINI_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_COOKIE_FILE", str(tmp_path / "cfg" / "cookies.txt"))
    monkeypatch.setenv("GEMINI_COOKIE_PATH", str(tmp_path / "state" / "cache"))
    monkeypatch.setattr(GeminiApp, "_STREAM_FLUSH_S", 0.0)


def _output(text, thoughts=None, cid="", rid="", rcid=""):
    return SimpleNamespace(text=text, thoughts=thoughts, metadata=[cid, rid], rcid=rcid)


class FakeChat(ChatSession):
    async def send_message_stream(self, prompt, files=None, temporary=False, deep_research=False,
                                  extended_thinking=False, **kwargs):
        client = self.geminiclient
        client.sent.append({"prompt": prompt, "think": extended_thinking, "model": self.model,
                            "metadata": list(self.metadata)})
        if client.fail_stream:
            yield _output("部分")
            raise RuntimeError("stream broke")
        for chunk in client.script:
            yield chunk
        if not self.cid:
            self.cid = client.new_cid


class FakeClient:
    def __init__(self, chats=(), histories=None, models=None):
        self.chats = [ChatInfo(cid=c, title=t, is_pinned=p, timestamp=0.0) for c, t, p in chats]
        self.histories = histories or {}
        self.models = models if models is not None else [
            SimpleNamespace(model_id="aaa", model_name="gemini-3-pro", display_name="Pro", is_available=True),
            SimpleNamespace(model_id="bbb", model_name="", display_name="Flash Lite", is_available=True),
            SimpleNamespace(model_id="zzz", model_name="gemini-off", display_name="Off", is_available=False),
        ]
        self._model_registry = {m.model_id: m for m in self.models}
        self._recent = list(self.chats)
        self.fetches, self.reads, self.deleted, self.sent = [], [], [], []
        self.script = [_output("好"), _output("好的", thoughts="想一想"), _output("好的,完成")]
        self.new_cid = "c_new"
        self.fail_stream = False
        self.usage_info = {"current_5h": {"remaining_credits": 2400}, "weekly": {"usage_percentage": 2}}

    async def _fetch_recent_chats(self, recent=13):
        self.fetches.append(recent)
        self._recent = list(self.chats[:recent])

    def list_chats(self):
        return list(self._recent)

    async def read_chat(self, cid, limit=10):
        self.reads.append(cid)
        return self.histories.get(cid)

    def start_chat(self, **kwargs):
        return FakeChat(self, **kwargs)

    async def delete_chat(self, cid):
        self.deleted.append(cid)
        self.chats = [c for c in self.chats if c.cid != cid]

    def list_models(self):
        return self.models


def _history(cid):
    # Newest first, as gemini_webapi returns it.
    return SimpleNamespace(turns=[
        SimpleNamespace(role="model", text="第二答", model_output=_output("第二答", cid=cid, rid="r2", rcid="rc2")),
        SimpleNamespace(role="user", text="第二问", model_output=None),
        SimpleNamespace(role="model", text="第一答", model_output=_output("第一答", thoughts="旧思考", cid=cid, rid="r1", rcid="rc1")),
        SimpleNamespace(role="user", text="第一问", model_output=None),
    ])


def _app(tmp_path, client=None, failure=None):
    async def factory():
        if failure is not None:
            raise failure
        return client

    return GeminiApp(client_factory=factory, model_file=tmp_path / "state" / "model.txt")


async def _settle(app, pilot, rounds=3):
    for _ in range(rounds):
        await app.workers.wait_for_complete()
        await pilot.pause()
        await asyncio.sleep(0.02)


def _run(app, scenario, size=(100, 30)):
    async def main():
        async with app.run_test(size=size) as pilot:
            await _settle(app, pilot)
            await scenario(app, pilot)

    asyncio.run(main())


def _status(app):
    return str(app.query_one("#status").content)


def _bubbles(app):
    return [(b.role, b.body_text) for b in app.query(gemini_widgets.Bubble)]


def _label(app, selector):
    return str(app.query_one(selector, Label).content)


def test_sidebar_syncs_web_history_and_remembers_first_model(tmp_path):
    client = FakeClient(chats=[("c1", "第一个", True), ("c2", "第二个", False)])

    async def scenario(app, pilot):
        rows = list(app.query(ChatRow))
        assert [r.cid for r in rows] == ["", "c1", "c2"] and rows[1].is_pinned
        assert client.fetches == [GeminiApp._RECENT_LIMIT]
        assert _label(app, "#sidebar-title") == " 会话 · 2"
        assert _label(app, "#topbar-sub") == "已连接" and _status(app) == "就绪。"
        assert _label(app, "#topbar-model") == "模型 3-pro"
        assert "2400" in _label(app, "#topbar-quota") and "2%" in _label(app, "#topbar-quota")
        model_notice = [t for r, t in _bubbles(app) if "你账号能用的模型" in t][0]
        assert "▸ gemini-3-pro" in model_notice and "Flash Lite" in model_notice and "gemini-off" not in model_notice

    _run(_app(tmp_path, client), scenario)
    assert load_saved_model(tmp_path / "state" / "model.txt") == ("aaa", False)


def test_opening_a_conversation_loads_history_once_and_continues_at_its_end(tmp_path):
    client = FakeClient(chats=[("c1", "旧会话", False)], histories={"c1": _history("c1")})

    async def scenario(app, pilot):
        app.query_one("#chatlist", ListView).index = 1
        app.query_one("#chatlist", ListView).action_select_cursor()
        await _settle(app, pilot)
        assert app.current_cid == "c1" and client.reads == ["c1"]
        assert [b for b in _bubbles(app)] == [("user", "第一问"), ("model", "第一答"), ("user", "第二问"), ("model", "第二答")]
        assert app.chat.metadata[:3] == ["c1", "r2", "rc2"]
        turns = app._conv_turns["c1"]
        assert turns[0][3] == ["c1", "", ""] and turns[2][3] == ["c1", "r1", "rc1"] and turns[1][4] == "旧思考"
        await app.action_new_chat()
        await app._open_existing("c1", "旧会话")
        await _settle(app, pilot)
        assert client.reads == ["c1"], "a cached conversation must not be re-read"

    _run(_app(tmp_path, client), scenario)


def test_send_streams_reply_with_thoughts_and_new_chat_joins_sidebar(tmp_path):
    client = FakeClient(chats=[("c1", "旧会话", False)])

    async def scenario(app, pilot):
        composer = app.query_one("#input", TextArea)
        composer.load_text("  你好  ")
        await pilot.press("ctrl+s")
        await _settle(app, pilot)
        assert client.sent[0]["prompt"] == "你好" and client.sent[0]["think"] is False
        assert client.sent[0]["model"] is client.models[0]
        bubble = list(app.query(gemini_widgets.Bubble))[-1]
        assert bubble.role == "model" and bubble.body_text == "好的,完成"
        assert list(bubble.query(Markdown)) and bubble._thought_box is not None and bubble._thought_box.collapsed
        assert app.current_cid == "c_new" and composer.text == ""
        assert app._conv_turns["c_new"][0][:2] == ("user", "你好") and app._conv_turns["c_new"][1][4] == "想一想"
        assert [r.cid for r in app.query(ChatRow)][:2] == ["", "c_new"]
        assert _status(app) == "就绪。"
        await pilot.press("ctrl+s")
        assert _status(app) == "输入框是空的,先打点字。"

    _run(_app(tmp_path, client), scenario)


def test_interrupted_stream_keeps_received_text(tmp_path):
    client = FakeClient()
    client.fail_stream = True

    async def scenario(app, pilot):
        app.query_one("#input", TextArea).load_text("问")
        await app.action_send()
        await _settle(app, pilot)
        reply = list(app.query(gemini_widgets.Bubble))[-1].body_text
        assert reply.startswith("部分\n\n[回复中断] RuntimeError: stream broke")
        assert app.sending is False

    _run(_app(tmp_path, client), scenario)


def test_model_cycle_persists_model_and_thinking_and_updates_live_chat(tmp_path):
    client = FakeClient()

    async def scenario(app, pilot):
        app.chat = app._start_chat(model=app._model_for_chat())
        seen, live = [], []
        for _ in range(5):
            await pilot.press("ctrl+g")
            seen.append((app.model, app.think))
            live.append(app.chat.model)
        assert seen == [("aaa", True), ("bbb", False), ("bbb", True), ("aaa", False), ("aaa", True)]
        assert [getattr(m, "model_id", m) for m in live] == ["aaa", "bbb", "bbb", "aaa", "aaa"]
        assert _label(app, "#topbar-model") == "模型 3-pro · 深思"
        assert "已切到 gemini-3-pro · 深思" in _status(app) and "共 4 个组合" in _status(app)
        app.query_one("#input", TextArea).load_text("深思一下")
        await app.action_send()
        await _settle(app, pilot)
        assert client.sent[-1]["think"] is True

    _run(_app(tmp_path, client), scenario)
    assert (tmp_path / "state" / "model.txt").read_text() == "aaa think\n"

    async def restart(app, pilot):
        assert (app.model, app.think) == ("aaa", True)
        assert _label(app, "#topbar-model") == "模型 3-pro · 深思"

    _run(_app(tmp_path, FakeClient()), restart)


def test_stale_remembered_model_is_replaced(tmp_path):
    save_model(tmp_path / "state" / "model.txt", "gone", True)

    async def scenario(app, pilot):
        assert app.model == "aaa"
        assert any("上次记住的模型已不可选" in t for _r, t in _bubbles(app))

    _run(_app(tmp_path, FakeClient()), scenario)
    assert load_saved_model(tmp_path / "state" / "model.txt") == ("aaa", True)


def test_model_file_round_trip_and_legacy_format(tmp_path):
    path = tmp_path / "m" / "model.txt"
    assert load_saved_model(path) == (None, False)
    path.parent.mkdir()
    path.write_text("abc123\n")
    assert load_saved_model(path) == ("abc123", False)
    save_model(path, "deadbeef", True)
    assert load_saved_model(path) == ("deadbeef", True) and (path.stat().st_mode & 0o777) == 0o600
    save_model(path, None, True)
    assert path.read_text() == "\n" and load_saved_model(path) == (None, False)
    path.write_bytes(b"\xff\xfe junk")
    assert load_saved_model(path) == (None, False)


def test_delete_needs_a_second_press_and_is_cancelled_by_other_actions(tmp_path):
    client = FakeClient(chats=[("c1", "要删的", False), ("c2", "留着", False)], histories={"c1": _history("c1")})

    async def scenario(app, pilot):
        # Ctrl+D is not a priority binding: inside the composer it stays TextArea's delete-right.
        app.query_one("#thread").focus()
        await pilot.press("ctrl+d")
        assert "没什么可删" in _status(app)
        await app._open_existing("c1", "要删的")
        await _settle(app, pilot)
        app.query_one("#thread").focus()
        await pilot.press("ctrl+d")
        assert "确认删除会话「要删的」" in _status(app) and client.deleted == []
        await app.action_new_chat()
        await app._open_existing("c1", "要删的")
        app.query_one("#thread").focus()
        await pilot.press("ctrl+d")
        assert client.deleted == []
        await pilot.press("ctrl+d")
        await _settle(app, pilot)
        assert client.deleted == ["c1"] and app.current_cid is None and "c1" not in app._conv_turns
        assert [r.cid for r in app.query(ChatRow)] == ["", "c2"]
        assert client.fetches[-1] == GeminiApp._RECENT_LIMIT

    _run(_app(tmp_path, client), scenario)


def test_refresh_skips_unchanged_sidebar_and_resets_open_chat_from_server(tmp_path):
    client = FakeClient(chats=[("c1", "会话", False)], histories={"c1": _history("c1")})

    async def scenario(app, pilot):
        rows_before = list(app.query(ChatRow))
        await pilot.press("ctrl+r")
        await _settle(app, pilot)
        assert client.fetches[-1] == GeminiApp._REFRESH_PROBE and _status(app) == "列表无变化,已跳过重建。"
        assert list(app.query(ChatRow)) == rows_before
        client.chats.insert(0, ChatInfo(cid="c0", title="新来的", is_pinned=False, timestamp=0.0))
        await pilot.press("ctrl+r")
        await _settle(app, pilot)
        assert [r.cid for r in app.query(ChatRow)] == ["", "c0", "c1"] and _status(app) == "已刷新会话列表。"
        await app._open_existing("c1", "会话")
        await _settle(app, pilot)
        app.query_one("#input", TextArea).load_text("改一下")
        await app.action_revise_last()
        assert app.query_one("#input", TextArea).text == "第二问" and len(app._conv_turns["c1"]) == 2
        assert app.chat.metadata[:3] == ["c1", "r1", "rc1"]
        await pilot.press("ctrl+r")
        await _settle(app, pilot)
        assert len(app._conv_turns["c1"]) == 4 and client.reads == ["c1", "c1"]
        assert "已从服务端重置为真实历史(4 轮)" in _status(app) and app.query_one("#input", TextArea).text == ""

    _run(_app(tmp_path, client), scenario)


def test_auth_failure_renders_guidance_and_ctrl_r_reconnects(tmp_path):
    attempts = []
    client = FakeClient(chats=[("c1", "会话", False)])

    async def factory():
        attempts.append(1)
        if len(attempts) == 1:
            raise GeminiAuthFailure("无法连上你的 Gemini 网页账号。STUB")
        return client

    app = GeminiApp(client_factory=factory, model_file=tmp_path / "state" / "model.txt")

    async def scenario(app, pilot):
        assert _label(app, "#topbar-sub") == "未连接"
        assert _status(app) == "未连接 —— 按上面的指引配置 cookie 后,Ctrl+R 重试。"
        assert any("STUB" in t for _r, t in _bubbles(app))
        await app.action_send()
        await pilot.press("ctrl+r")
        await _settle(app, pilot)
        assert len(attempts) == 2 and app.client is client and _label(app, "#topbar-sub") == "已连接"

    _run(app, scenario)


def test_unexpected_connect_error_is_shown(tmp_path):
    async def scenario(app, pilot):
        assert any("连接失败:OSError: boom" in t for _r, t in _bubbles(app))
        assert _status(app) == "连接失败,Ctrl+R 重试。"

    _run(_app(tmp_path, failure=OSError("boom")), scenario)


def _wrapped(app):
    cells = list(app.query(MarkdownTableCellContents))
    return sum(1 for c in cells if c.size.height > 1)


@pytest.mark.parametrize("cols", [50, 100])
def test_wide_table_and_long_fence_scroll_by_keyboard(tmp_path, cols):
    async def scenario(app, pilot):
        app._render_bubble("model", WIDE + "\n" + LONG_FENCE, markdown=True)
        await _settle(app, pilot)
        table = app.query(MarkdownTable).first()
        assert _wrapped(app) == 0 and table.max_scroll_x > 0 and table.focusable
        table.focus()
        await pilot.pause()
        before = table.scroll_x
        await pilot.press("right", "right", "right")
        await _settle(app, pilot)
        assert table.scroll_x > before
        fence = app.query(MarkdownFence).first()
        assert fence.max_scroll_x > 0 and fence.focusable and fence.styles.scrollbar_size_horizontal > 0
        fence.focus()
        await pilot.pause()
        fence.scroll_to(x=0, animate=False)
        await pilot.press("shift+right")
        settled = -1.0
        for _ in range(40):
            await asyncio.sleep(0.05)
            if abs(fence.scroll_x - settled) < 0.01:
                break
            settled = fence.scroll_x
        assert fence.scroll_x >= min(fence.size.width - 2, fence.max_scroll_x)

    _run(_app(tmp_path, FakeClient()), scenario, size=(cols, 30))


def test_narrow_table_matches_native_width_and_short_blocks_skip_tab_order(tmp_path):
    widths = {}

    async def measure(app, pilot, cls, key):
        from textual.containers import Vertical

        wrap = Vertical(classes="bubble model")
        app.query_one("#thread").mount(wrap)
        await pilot.pause()
        wrap.mount(cls(NARROW + "\n```\nok\n```\n", classes="bubble-body"))
        await _settle(app, pilot)
        widths[key] = app.query(MarkdownTableContent).first().size.width
        if key == "ours":
            assert app.query(MarkdownTable).first().focusable is False
            assert app.query(MarkdownFence).first().focusable is False

    _run(_app(tmp_path, FakeClient()), lambda a, p: measure(a, p, Markdown, "native"), size=(50, 30))
    _run(_app(tmp_path, FakeClient()), lambda a, p: measure(a, p, gemini_widgets.BubbleMarkdown, "ours"), size=(50, 30))
    assert widths["native"] == widths["ours"]


def test_long_h3_wraps_inside_the_pane(tmp_path):
    async def scenario(app, pilot):
        app._render_bubble("model", LONG_HEAD, markdown=True)
        await _settle(app, pilot)
        heading = [b for b in app.query("MarkdownH3")][0]
        assert heading.size.width <= app.query_one("#thread").size.width and heading.size.height > 1

    _run(_app(tmp_path, FakeClient()), scenario, size=(50, 30))


def test_markdown_falls_back_when_private_blocks_move(monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "textual.widgets._markdown", None)
    assert gemini_widgets.make_markdown_class() is Markdown


@pytest.mark.parametrize(("size", "compact"), [((50, 24), True), ((50, 40), True), ((120, 20), True), ((120, 40), False)])
def test_compact_layout_thresholds(tmp_path, size, compact):
    async def scenario(app, pilot):
        assert app.screen.has_class("-compact") is compact
        assert app.query_one("#sidebar").display is (not compact)
        assert app.query_one("#buttonbar").display is (not compact)
        assert app.query_one("Footer").size.height == 2
        bubble = app._render_bubble("model", "一句话", markdown=True)
        await _settle(app, pilot)
        assert bubble.styles.margin.top == (0 if compact else 1)

    _run(_app(tmp_path, FakeClient()), scenario, size=size)


def test_explicit_sidebar_choice_survives_resize_and_works_while_typing(tmp_path):
    async def scenario(app, pilot):
        composer = app.query_one("#input", TextArea)
        composer.focus()
        composer.text = "半句话"
        composer.move_cursor((0, 1))
        await pilot.pause()
        footer = {k.description for k in app.query(FooterKey) if k.region.width > 0}
        assert "侧栏" in footer and "发送" in footer
        await pilot.press("ctrl+k")
        assert app.query_one("#sidebar").display is True and composer.text == "半句话"
        app._apply_compact()
        assert app.query_one("#sidebar").display is True
        await pilot.click("#topbar-menu")
        await pilot.pause()
        assert app.query_one("#sidebar").display is False

    _run(_app(tmp_path, FakeClient()), scenario, size=(50, 24))


def test_quit_and_delete_are_never_footer_touch_targets(tmp_path):
    async def scenario(app, pilot):
        idle = {k.key for k in app.query(FooterKey) if k.region.width > 0}
        app._render_bubble("model", WIDE, markdown=True)
        await _settle(app, pilot)
        app.set_focus(app.query(MarkdownTable).first())
        await pilot.pause()
        on_table = {k.key for k in app.query(FooterKey) if k.region.width > 0}
        assert "left" in on_table
        assert not ({"ctrl+q", "ctrl+d"} & (idle | on_table))
        assert app.screen.active_bindings["ctrl+q"].binding.priority
        assert not ({"ctrl+n", "ctrl+t", "ctrl+o"} & {b.key for b in GeminiApp.BINDINGS})
        over = [k.description for k in app.query(FooterKey) if k.region.right > app.query_one("Footer").size.width]
        assert app.size.width != 50 or not over

    _run(_app(tmp_path, FakeClient()), scenario, size=(80, 30))


def test_top_bar_shows_model_without_redundant_product_name(tmp_path):
    async def scenario(app, pilot):
        app._set_subtitle("新对话")
        await pilot.pause()
        bar = " ".join(str(getattr(w, "content", "")) for w in app.query_one("#topbar").query("Static"))
        assert bar.lower().count("gemini") == 0 and "3-pro" in bar
        assert _label(app, "#topbar-sub") == "新对话"
        app.client = None
        app._update_quota_label()
        assert _label(app, "#topbar-quota") == ""

    _run(_app(tmp_path, FakeClient()), scenario, size=(50, 24))


def test_start_chat_gives_each_session_private_metadata(tmp_path):
    from gemini_webapi import constants

    async def scenario(app, pilot):
        first = app._start_chat(metadata=["c1", "r1", "rc1"])
        second = app._start_chat()
        second.metadata = ["c2", "r2", "rc2"]
        assert first.metadata[:3] == ["c1", "r1", "rc1"]
        assert constants.DEFAULT_METADATA[:3] == ["", "", ""]
        assert not app._upstream_warned

    _run(_app(tmp_path, FakeClient()), scenario)


def test_quit_key_exits_even_from_the_composer(tmp_path):
    app = _app(tmp_path, FakeClient())

    async def scenario(app, pilot):
        app.query_one("#input", TextArea).focus()
        await pilot.pause()
        await pilot.press("ctrl+q")
        await pilot.pause()
        assert app._exit

    _run(app, scenario)


def test_dependency_preflight_reports_missing_backend(monkeypatch, capsys):
    assert gemini_tui.dependency_problem() is None
    monkeypatch.setitem(__import__("sys").modules, "browser_cookie3", None)
    problem = gemini_tui.dependency_problem()
    assert problem and "gemini-webapi[browser]>=2.1.1" in problem
    assert gemini_tui.main() == 1 and "dependencies are incomplete" in capsys.readouterr().err


def test_relative_time_and_new_chat_row():
    assert gemini_widgets.relative_time(0) == ""
    assert gemini_widgets.relative_time(1000, now=1000 + 180) == "3m"
    assert gemini_widgets.relative_time(1000, now=1000 + 5 * 3600) == "5h"
    assert gemini_widgets.relative_time(1000, now=1000 + 2 * 86400) == "2d"
    assert ChatRow("", "", False, 0.0).cid == ""
    assert ChatRow("c", "", False, 0.0).title == "(无标题)"
    assert isinstance(Path(gemini_tui.default_model_file()), Path)


def test_gemini_tui_wrapper_manifest_cli(capsys, monkeypatch):
    import json
    import sys

    assert gemini_tui.main(["--wrapper-manifest"]) == 0
    manifest = json.loads(capsys.readouterr().out)
    assert manifest == gemini_tui.wrapper_manifest()
    assert manifest["schema_version"] == 1
    assert manifest["name"] == "gemini-tui"
    assert manifest["cli"]["commands"][0]["entrypoint"].endswith(":cli_main")

    monkeypatch.setattr(sys, "argv", ["gemini-tui", "--wrapper-manifest"])
    assert gemini_tui.cli_main() == 0
    assert json.loads(capsys.readouterr().out) == manifest

