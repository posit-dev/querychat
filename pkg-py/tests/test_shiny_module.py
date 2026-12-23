"""Tests for the Shiny module UI and server wiring."""

from __future__ import annotations

import os
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from htmltools import TagList

from shiny import ui


def fake_table_set(source, executor):
    return SimpleNamespace(
        data_sources={"t": source}, executor=executor, table_names=["t"]
    )


@pytest.fixture(autouse=True)
def set_dummy_api_key():
    old = os.environ.get("OPENAI_API_KEY")
    os.environ["OPENAI_API_KEY"] = "sk-dummy"
    yield
    if old is not None:
        os.environ["OPENAI_API_KEY"] = old
    else:
        del os.environ["OPENAI_API_KEY"]


def _fake_chat_ui(*args, **kwargs):
    """Return a real Tag so htmltools accepts it; stash kwargs for inspection."""
    _fake_chat_ui.last_kwargs = kwargs
    return ui.div()


_fake_chat_ui.last_kwargs: dict = {}


def test_mod_ui_defers_attachments_default_to_shinychat():
    """mod_ui() omits allow_attachments so shinychat's client-based auto-enable applies."""
    from querychat._shiny_module import mod_ui

    with patch("querychat._shiny_module.shinychat.chat_ui", side_effect=_fake_chat_ui):
        mod_ui("test")  # id is required — @module.ui injects it as first positional arg
        assert "allow_attachments" not in _fake_chat_ui.last_kwargs


def test_mod_ui_allow_attachments_can_be_overridden():
    """Passing allow_attachments=False should disable the affordance."""
    from querychat._shiny_module import mod_ui

    with patch("querychat._shiny_module.shinychat.chat_ui", side_effect=_fake_chat_ui):
        mod_ui("test", allow_attachments=False)
        assert _fake_chat_ui.last_kwargs.get("allow_attachments") is False


def test_mod_ui_scopes_handoff_roots_and_deduplicates_assets():
    # Uses the real shinychat.chat_ui: the handoff panel and dependencies ride
    # inside chat_ui(footer=), so a fake chat_ui would swallow them.
    from querychat._shiny_module import mod_ui

    rendered = TagList(mod_ui("first"), mod_ui("second")).render()

    assert 'id="first-handoff_root"' in rendered["html"]
    assert 'id="second-handoff_root"' in rendered["html"]
    dependency_names = [dependency.name for dependency in rendered["dependencies"]]
    assert dependency_names.count("querychat-handoff") == 1


def test_mod_ui_injects_extras_via_footer_and_merges_user_footer():
    from querychat._shiny_module import mod_ui

    html = str(mod_ui("test", footer=ui.div(id="my-footer")))
    assert 'id="my-footer"' in html
    assert "querychat-extras" in html


def _unwrap_module_server(decorated):
    """
    Recover the undecorated function wrapped by @module.server.

    shiny's module.server decorator closes over the original function under the
    freevar name "fn"; look it up by name rather than assuming a cell index, since
    the closure's cell order isn't part of shiny's public contract.
    """
    code = decorated.__code__
    idx = code.co_freevars.index("fn")
    return decorated.__closure__[idx].cell_contents


def test_mod_server_passes_client_and_history_to_chat():
    """After this change, Chat is constructed with client= and history=."""
    from unittest.mock import MagicMock, patch

    from querychat._shiny_module import mod_server

    captured = {}

    fake_chat_instance = MagicMock()

    def fake_chat_constructor(
        id, *, client=None, greeting=None, history=None, **kwargs
    ):
        captured["client"] = client
        captured["greeting"] = greeting
        captured["history"] = history
        return fake_chat_instance

    fake_source = MagicMock()
    fake_source.get_data.return_value = []
    fake_executor = MagicMock()
    fake_executor.execute_query.return_value = []

    client_factory = MagicMock(return_value=MagicMock(spec=["stream_async"]))
    handoff_server_mock = MagicMock()

    inner_fn = _unwrap_module_server(mod_server)

    describe_data = MagicMock()
    fake_input = MagicMock()
    fake_input.__getitem__ = MagicMock(return_value=MagicMock())
    fake_session = MagicMock()
    fake_session.is_stub_session.return_value = False

    with (
        patch(
            "querychat._shiny_module.shinychat.Chat", side_effect=fake_chat_constructor
        ),
        patch("querychat._shiny_module.has_viz_tool", return_value=False),
        patch(
            "querychat._shiny_module.handoff_server",
            handoff_server_mock,
            create=True,
        ),
    ):
        inner_fn(
            fake_input,
            MagicMock(),
            fake_session,
            table_set=fake_table_set(fake_source, fake_executor),
            greeting=None,
            client=client_factory,
            describe_data=describe_data,
            history=True,
            tools=None,
            greeter=MagicMock(),
        )

    assert captured.get("client") is not None, "client= should be passed to Chat"
    assert captured.get("history") is True, "history= should be forwarded verbatim"
    assert callable(captured.get("greeting")), "greeting= should be a callable"
    assert client_factory.call_args.kwargs["handoff_available"] is True
    assert set(client_factory.call_args.kwargs) == {
        "update_dashboard",
        "reset_dashboard",
        "visualize",
        "handoff_available",
        "tools",
    }
    handoff_server_mock.assert_called_once()
    assert handoff_server_mock.call_args.kwargs["data_sources"] == {"t": fake_source}
    assert handoff_server_mock.call_args.kwargs["describe_data"] is describe_data


def test_mod_server_generates_greeting_from_session_snapshot_not_live_state():
    """
    _make_greeting() must render from this session's own snapshot, not the
    shared live state, which a later session's server(data_source=...) call
    may have mutated before an earlier session's greeting streams.
    """
    import asyncio
    from unittest.mock import AsyncMock, MagicMock, patch

    from querychat._shiny_module import mod_server

    captured = {}

    def fake_chat_constructor(
        id, *, client=None, greeting=None, history=None, **kwargs
    ):
        captured["greeting"] = greeting
        return MagicMock()

    fake_source = MagicMock()
    fake_source.get_data.return_value = []
    fake_executor = MagicMock()
    fake_executor.execute_query.return_value = []

    def client_factory(**kwargs):
        return MagicMock(spec=["stream_async"])

    fake_greeter = MagicMock()
    fake_greeter.generate_async = AsyncMock(return_value=MagicMock())
    fake_greeting_base = MagicMock()
    table_set = fake_table_set(fake_source, fake_executor)

    inner_fn = _unwrap_module_server(mod_server)

    fake_input = MagicMock()
    fake_input.__getitem__ = MagicMock(return_value=MagicMock())
    fake_session = MagicMock()
    fake_session.is_stub_session.return_value = False

    with (
        patch(
            "querychat._shiny_module.shinychat.Chat", side_effect=fake_chat_constructor
        ),
        patch("querychat._shiny_module.has_viz_tool", return_value=False),
        patch(
            "querychat._shiny_module.shinychat.chat_greeting", return_value=MagicMock()
        ),
    ):
        inner_fn(
            fake_input,
            MagicMock(),
            fake_session,
            table_set=table_set,
            greeting=None,
            client=client_factory,
            describe_data=MagicMock(),
            history=True,
            tools=None,
            greeter=fake_greeter,
            greeting_base=fake_greeting_base,
            greeting_tables=["t"],
        )

    asyncio.run(captured["greeting"]())

    fake_greeter.generate_async.assert_called_once_with(
        base=fake_greeting_base,
        tables=["t"],
        table_set=table_set,
    )


def test_mod_server_registers_chat_bookmarking_with_no_auto_trigger_when_history_not_bookmark_mode():
    """
    Chat.enable_bookmarking() is called when `history` isn't bookmark mode, so
    the chat client's own state round-trips through Shiny bookmarks whenever
    the host app has bookmarking enabled. It's called with bookmark_on=None so
    `history` (or the host app) remains the sole source of *when* to
    bookmark, not shinychat's own auto-trigger.
    """
    from unittest.mock import MagicMock, patch

    from querychat._shiny_module import mod_server

    fake_chat_instance = MagicMock()

    def fake_chat_constructor(
        id, *, client=None, greeting=None, history=None, **kwargs
    ):
        return fake_chat_instance

    fake_source = MagicMock()
    fake_source.get_data.return_value = []
    fake_executor = MagicMock()
    fake_executor.execute_query.return_value = []

    def client_factory(**kwargs):
        return MagicMock(spec=["stream_async"])

    inner_fn = _unwrap_module_server(mod_server)

    fake_input = MagicMock()
    fake_input.__getitem__ = MagicMock(return_value=MagicMock())
    fake_session = MagicMock()
    fake_session.is_stub_session.return_value = False

    with (
        patch(
            "querychat._shiny_module.shinychat.Chat", side_effect=fake_chat_constructor
        ),
        patch("querychat._shiny_module.has_viz_tool", return_value=False),
    ):
        inner_fn(
            fake_input,
            MagicMock(),
            fake_session,
            table_set=fake_table_set(fake_source, fake_executor),
            greeting=None,
            client=client_factory,
            describe_data=MagicMock(),
            history=True,
            tools=None,
            greeter=MagicMock(),
        )

    fake_chat_instance.enable_bookmarking.assert_called_once()
    _, kwargs = fake_chat_instance.enable_bookmarking.call_args
    assert kwargs.get("bookmark_on") is None


def test_mod_server_skips_chat_bookmarking_when_history_is_bookmark_mode():
    """
    Chat.enable_bookmarking() is skipped when `history` is bookmark mode --
    shinychat_chat.history is already enabled for this chat/client in that
    case, and shinychat treats it and enable_bookmarking() as mutually
    exclusive.
    """
    from unittest.mock import MagicMock, patch

    from querychat._shiny_module import mod_server
    from shinychat.types import HistoryOptions

    fake_chat_instance = MagicMock()

    def fake_chat_constructor(
        id, *, client=None, greeting=None, history=None, **kwargs
    ):
        return fake_chat_instance

    fake_source = MagicMock()
    fake_source.get_data.return_value = []
    fake_executor = MagicMock()
    fake_executor.execute_query.return_value = []

    def client_factory(**kwargs):
        return MagicMock(spec=["stream_async"])

    inner_fn = _unwrap_module_server(mod_server)

    fake_input = MagicMock()
    fake_input.__getitem__ = MagicMock(return_value=MagicMock())
    fake_session = MagicMock()
    fake_session.is_stub_session.return_value = False

    with (
        patch(
            "querychat._shiny_module.shinychat.Chat", side_effect=fake_chat_constructor
        ),
        patch("querychat._shiny_module.has_viz_tool", return_value=False),
    ):
        inner_fn(
            fake_input,
            MagicMock(),
            fake_session,
            table_set=fake_table_set(fake_source, fake_executor),
            greeting=None,
            client=client_factory,
            describe_data=MagicMock(),
            history=HistoryOptions(restore_mode="bookmark"),
            tools=None,
            greeter=MagicMock(),
        )

    fake_chat_instance.enable_bookmarking.assert_not_called()


def test_mod_server_registers_app_state_with_both_bookmark_and_history_hooks():
    """App state callbacks must always register with both APIs, unconditionally."""
    from unittest.mock import MagicMock, patch

    from querychat._shiny_module import mod_server

    fake_chat_instance = MagicMock()

    def fake_chat_constructor(
        id, *, client=None, greeting=None, history=None, **kwargs
    ):
        return fake_chat_instance

    fake_source = MagicMock()
    fake_source.get_data.return_value = []
    fake_executor = MagicMock()
    fake_executor.execute_query.return_value = []

    def client_factory(**kwargs):
        return MagicMock(spec=["stream_async"])

    inner_fn = _unwrap_module_server(mod_server)

    fake_input = MagicMock()
    fake_input.__getitem__ = MagicMock(return_value=MagicMock())
    fake_session = MagicMock()
    fake_session.is_stub_session.return_value = False
    fake_session.bookmark = MagicMock()
    fake_session.bookmark.exclude = []

    with (
        patch(
            "querychat._shiny_module.shinychat.Chat", side_effect=fake_chat_constructor
        ),
        patch("querychat._shiny_module.has_viz_tool", return_value=False),
    ):
        inner_fn(
            fake_input,
            MagicMock(),
            fake_session,
            table_set=fake_table_set(fake_source, fake_executor),
            greeting=None,
            client=client_factory,
            describe_data=MagicMock(),
            history=False,  # even with history disabled, registration must still happen
            tools=None,
            greeter=MagicMock(),
        )

    assert "chat_update" in fake_session.bookmark.exclude
    assert fake_session.bookmark.on_bookmark.call_count == 2
    assert fake_session.bookmark.on_restore.call_count == 2
    assert fake_chat_instance.history.on_save.call_count == 2
    assert fake_chat_instance.history.on_restore.call_count == 2


def test_shinychat_chat_contract_used_by_mod_server():
    """
    Thin, non-mocked check of the shinychat surface mod_server() depends on.

    Every other test above patches `shinychat.Chat` with a fake constructor,
    so an upstream rename/removal of `Chat(client=, greeting=, history=)`,
    `.history.on_save()`/`.history.on_restore()`, or
    `.enable_bookmarking(client, bookmark_on=)` wouldn't turn any of them red.
    This constructs the real shinychat.Chat and calls the real methods with
    the same arguments mod_server() uses, so it does.
    """
    from unittest.mock import MagicMock

    import shinychat
    from shiny._namespaces import Root
    from shiny.session import session_context

    mock_session = MagicMock()
    mock_session.ns = Root
    mock_session.app = None

    with session_context(mock_session):
        chat = shinychat.Chat("chat", client=MagicMock(), greeting=None, history=True)

        @chat.history.on_save
        def _on_save(values):
            return values

        @chat.history.on_restore
        def _on_restore(values):
            return values

        chat.enable_bookmarking(MagicMock(), bookmark_on=None)

    assert _on_save in chat.history._save_callbacks
    assert _on_restore in chat.history._restore_callbacks
