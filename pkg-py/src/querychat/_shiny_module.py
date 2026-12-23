from __future__ import annotations

import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, TypedDict, Union, cast

import chatlas
import shinychat
from narwhals.stable.v1.typing import IntoFrameT
from shinychat.types import HistoryOptions

from shiny import module, reactive, ui

from ._handoff_panel import handoff_panel_ui
from ._handoff_server import handoff_server
from ._querychat_core import warn_multi_table_flat_accessor
from ._table_accessor import TableAccessor
from ._viz_altair_widget import AltairWidget
from ._viz_ggsql import ExecutorReader
from ._viz_utils import has_viz_tool, preload_viz_deps_server, preload_viz_deps_ui

if TYPE_CHECKING:
    from collections.abc import Callable

    from shiny.bookmark import BookmarkState, RestoreState

    from shiny import Inputs, Outputs, Session

    from ._datasource import DataSource
    from ._query_executor import QueryExecutor
    from ._querychat_greeter import QueryChatGreeter
    from ._table_set import TableSet
    from ._viz_tools import VisualizeData
    from .types import UpdateDashboardData

ReactiveString = reactive.Value[str]
"""A reactive string value."""
ReactiveStringOrNone = reactive.Value[Union[str, None]]
"""A reactive string (or None) value."""


class VizWidgetEntry(TypedDict):
    """A bookmarked visualization widget: enough state to re-register on restore."""

    widget_id: str
    ggsql: str


CHAT_ID = "chat"


class _DeferredStubChatClient:
    """Placeholder chat client for deferred stub sessions."""

    def __getattr__(self, _name: str):
        raise RuntimeError(
            "Chat client is unavailable during stub session before data_source is set."
        )


ServerClient = chatlas.Chat | _DeferredStubChatClient


@dataclass
class TableState(Generic[IntoFrameT]):
    """Per-table reactive state."""

    sql: ReactiveStringOrNone
    title: ReactiveStringOrNone
    df: Callable[[], IntoFrameT]


@module.ui
def mod_ui(*, preload_viz: bool = False, **kwargs):
    return shinychat.chat_ui(
        CHAT_ID, **add_footer_and_class(kwargs, preload_viz=preload_viz)
    )


@module.ui
def mod_page(title, *, preload_viz: bool = False, **kwargs):
    return shinychat.page_chat(
        title, id=CHAT_ID, **add_footer_and_class(kwargs, preload_viz=preload_viz)
    )


def querychat_extras(*, preload_viz: bool):
    # The footer is the only child-injection point in chat_ui()/page_chat();
    # styles.css collapses it when it holds only these extras.
    return ui.div(
        querychat_head_content(),
        handoff_panel_ui(),
        preload_viz_deps_ui() if preload_viz else None,
        class_="querychat-extras",
    )


def add_footer_and_class(kwargs: dict, *, preload_viz: bool) -> dict:
    # Builds namespaced IDs: callers outside a module context (Express's
    # page()) must wrap this in namespace_context().
    user_footer = kwargs.pop("footer", None)
    extras = querychat_extras(preload_viz=preload_viz)
    kwargs["footer"] = (
        ui.TagList(user_footer, extras) if user_footer is not None else extras
    )
    user_class = kwargs.pop("class_", None) or ""
    kwargs["class_"] = f"querychat {user_class}".strip()
    return kwargs


def querychat_head_content():
    css_path = Path(__file__).parent / "static" / "css" / "styles.css"
    js_path = Path(__file__).parent / "static" / "js" / "querychat.js"
    return ui.head_content(
        ui.include_css(css_path),
        ui.include_js(js_path),
    )


class _MultiTableWarnReactive:
    """Proxy that warns once per session and delegates to the primary table's reactive value."""

    def __init__(
        self,
        primary: ReactiveStringOrNone,
        accessor_name: str,
        primary_table: str,
        table_list: str,
    ) -> None:
        self._primary = primary
        self._accessor_name = accessor_name
        self._primary_table = primary_table
        self._table_list = table_list
        self._warned = False

    def _warn(self) -> None:
        if not self._warned:
            self._warned = True
            warn_multi_table_flat_accessor(
                self._accessor_name, self._primary_table, self._table_list, stacklevel=4
            )

    def __call__(self) -> str | None:
        self._warn()
        return self._primary.get()

    def get(self) -> str | None:
        self._warn()
        return self._primary.get()

    def set(self, value: str | None) -> None:
        self._primary.set(value)


class ServerValues(Generic[IntoFrameT]):
    """
    Session-specific reactive values and client returned by QueryChat.server().

    Each session gets its own ServerValues to ensure proper isolation
    between concurrent sessions.

    Attributes
    ----------
    df
        Reactive Calc returning the current filtered data frame.
        With multiple tables, warns and defaults to the primary table; use ``.table('name').df()``.
    sql
        Reactive Value for the current SQL query string.
        With multiple tables, warns and defaults to the primary table; use ``.table('name').sql``.
    title
        Reactive Value for the current title.
        With multiple tables, warns and defaults to the primary table; use ``.table('name').title``.
    tables
        Per-table reactive state dict. Keys are table names.
    client
        Session chat client.
    current_table
        The name of the most recently queried table, or ``None`` if no query
        has been run yet. Call ``.current_table()`` to read reactively.
    chat
        The underlying ``shinychat.Chat`` instance for this session, or
        ``None`` in stub sessions. Useful for driving chat-level UI such as
        the drawer (e.g. ``vals.chat.drawer.show()``).

    """

    def __init__(
        self,
        *,
        df: Callable[[], IntoFrameT],
        sql: ReactiveStringOrNone,
        title: ReactiveStringOrNone,
        tables: dict[str, TableState[IntoFrameT]],
        client: ServerClient,
        data_sources: dict[str, DataSource[IntoFrameT]],
        current_table: ReactiveStringOrNone,
        chat: shinychat.Chat | None = None,
    ):
        self.df = df
        self.sql = sql
        self.title = title
        self._tables = tables
        self.client = client
        self._data_sources = data_sources
        self._current_table_rv = current_table
        self.chat = chat

    def table(self, name: str) -> TableAccessor:
        """
        Get a per-table accessor with reactive state.

        Parameters
        ----------
        name
            Table name.

        Returns
        -------
        TableAccessor
            Accessor with df(), sql(), title() backed by per-session state.

        """
        if name not in self._tables:
            available = ", ".join(f"'{n}'" for n in self._tables)
            raise ValueError(f"Table '{name}' not found. Available: {available}")
        return TableAccessor(name, self._data_sources[name], state=self._tables[name])

    def table_names(self) -> list[str]:
        """Return the names of all registered tables."""
        return list(self._tables.keys())

    def current_table(self) -> str | None:
        """Return the name of the most recently queried table, or None (reactive)."""
        return self._current_table_rv.get()


@module.server
def mod_server(
    input: Inputs,
    output: Outputs,
    session: Session,
    *,
    table_set: TableSet[IntoFrameT] | None,
    greeting: str | None,
    client: Callable[..., chatlas.Chat],
    table_schema: Callable[[str], str],
    history: bool | HistoryOptions,
    tools: set[str] | None = None,
    greeter: QueryChatGreeter,
    greeting_base: chatlas.Chat | None = None,
    greeting_tables: list[str] | None = None,
) -> ServerValues[IntoFrameT]:
    if not callable(client):
        raise TypeError("mod_server() requires a callable client factory.")

    table_states: dict[str, TableState[IntoFrameT]] = {}
    _current_table: ReactiveStringOrNone = ReactiveStringOrNone(None)

    def _make_table_state(
        source: DataSource[IntoFrameT], exec: QueryExecutor
    ) -> TableState[IntoFrameT]:
        table_sql = ReactiveStringOrNone(None)
        table_title = ReactiveStringOrNone(None)

        @reactive.calc
        def filtered_df() -> IntoFrameT:
            query = table_sql.get()
            if query:
                # The executor is built from this source, so its result
                # backend matches the source's IntoFrameT (QueryResult is
                # the wider union across all source types).
                return cast("IntoFrameT", exec.execute_query(query))
            return source.get_data()

        return TableState(sql=table_sql, title=table_title, df=filtered_df)

    def update_dashboard(data: UpdateDashboardData):
        table_name = data["table"]
        if table_name in table_states:
            table_states[table_name].sql.set(data["query"])
            table_states[table_name].title.set(data["title"])
            _current_table.set(table_name)

    def reset_dashboard(table_name: str):
        if table_name in table_states:
            table_states[table_name].sql.set(None)
            table_states[table_name].title.set(None)
            _current_table.set(table_name)

    viz_widgets: list[VizWidgetEntry] = []

    def on_visualize(data: VisualizeData):
        viz_widgets.append({"widget_id": data["widget_id"], "ggsql": data["ggsql"]})

    def build_chat_client() -> chatlas.Chat:
        return client(
            update_dashboard=update_dashboard,
            reset_dashboard=reset_dashboard,
            visualize=on_visualize,
            handoff_available=True,
            tools=tools,
        )

    # Short-circuit for stub sessions (e.g. 1st run of an Express app)
    # table_set may be None during stub session for deferred pattern
    if session.is_stub_session():
        # Mock the error that would otherwise occur in a real session
        def _stub_df():
            raise RuntimeError("RuntimeError: No current reactive context")

        stub_client = (
            _DeferredStubChatClient() if table_set is None else build_chat_client()
        )

        return ServerValues(
            df=_stub_df,
            sql=ReactiveStringOrNone(None),
            title=ReactiveStringOrNone(None),
            tables={},
            client=stub_client,
            data_sources=dict(table_set.data_sources) if table_set else {},
            current_table=ReactiveStringOrNone(None),
        )

    if table_set is None:
        raise RuntimeError(
            "At least one table must be registered before the session starts. "
            "Call add_table() before server(), or pass the data to the QueryChat constructor."
        )

    data_sources = dict(table_set.data_sources)
    executor = table_set.executor

    for name, source in data_sources.items():
        table_states[name] = _make_table_state(source, executor)

    # Build the session-specific chat client through QueryChat.client(...).
    chat = build_chat_client()

    if has_viz_tool(tools):
        preload_viz_deps_server()

    async def _make_greeting():
        # shinychat invokes this asynchronously, so there's no useful caller frame
        # to point to — stacklevel=1 just points at this line.
        warnings.warn(
            "No greeting provided to `QueryChat()`. Using the LLM `client` to generate one now. "
            "For faster startup, lower cost, and determinism, consider providing a greeting "
            "to `QueryChat()` and `.generate_greeting()` to generate one beforehand.",
            GreetWarning,
            stacklevel=1,
        )
        stream = await greeter.generate_async(
            base=greeting_base,
            tables=greeting_tables,
            table_set=table_set,
        )
        return shinychat.chat_greeting(stream, persistent=True)

    greeting_arg = (
        _make_greeting
        if greeting is None
        else shinychat.chat_greeting(greeting, persistent=True)
    )

    shinychat_chat = shinychat.Chat(
        CHAT_ID,
        client=chat,
        greeting=greeting_arg,
        history=history,
    )

    handoff_server(
        input,
        session,
        chat,
        data_sources=data_sources,
        table_schema=table_schema,
        shinychat_chat=shinychat_chat,
        chat_history_enabled=history is not False,
    )

    # Skipped when `history` is already in bookmark mode: shinychat_chat.history
    # is then already enabled for this chat/client, and shinychat treats it and
    # enable_bookmarking() as mutually exclusive. Otherwise, register
    # enable_bookmarking() so the chat client's own state (and greeting) still
    # round-trip through Shiny bookmarks the host app might trigger for
    # unrelated reasons. Only the save/restore hooks are wanted here; the
    # automatic bookmark trigger is turned off (bookmark_on=None) so `history`
    # (or the host app) remains the sole source of *when* to bookmark.
    history_is_bookmark_mode = (
        isinstance(history, HistoryOptions) and history.restore_mode == "bookmark"
    )
    if not history_is_bookmark_mode:
        shinychat_chat.enable_bookmarking(chat, bookmark_on=None)

    # Handle update button clicks
    @reactive.effect
    @reactive.event(input.chat_update)
    def _():
        update = input.chat_update()
        if update is None or not isinstance(update, dict):
            return
        table_name = update.get("table", "")
        new_query = update.get("query") or None  # "" → None (reset)
        new_title = update.get("title") or None
        if table_name and table_name in table_states:
            table_states[table_name].sql.set(new_query)
            table_states[table_name].title.set(new_title)
            _current_table.set(table_name)

    def build_state_snapshot() -> dict[str, Any]:
        snapshot: dict[str, Any] = {}
        for name, state in table_states.items():
            snapshot[f"querychat_sql_{name}"] = state.sql.get()
            snapshot[f"querychat_title_{name}"] = state.title.get()
        if viz_widgets:
            snapshot["querychat_viz_widgets"] = list(viz_widgets)
        return snapshot

    def apply_state_snapshot(vals: dict[str, Any]) -> None:
        last_restored: str | None = None
        for name, state in table_states.items():
            if f"querychat_sql_{name}" in vals:
                state.sql.set(vals[f"querychat_sql_{name}"])
                if vals[f"querychat_sql_{name}"] is not None:
                    last_restored = name
            if f"querychat_title_{name}" in vals:
                state.title.set(vals[f"querychat_title_{name}"])
        if last_restored is not None:
            _current_table.set(last_restored)
        if "querychat_viz_widgets" in vals:
            restored = restore_viz_widgets(executor, vals["querychat_viz_widgets"])
            viz_widgets[:] = restored

    # Registered unconditionally: both registrations are no-ops unless the
    # corresponding persistence layer (Shiny's own bookmarking, or shinychat's
    # history) is actually active in the host app. In restore_mode="bookmark",
    # shinychat's history-save triggers a real Shiny bookmark internally, so both
    # callbacks fire for the same event -- the snapshot is written twice,
    # harmlessly, since it's idempotent.
    session.bookmark.exclude.append("chat_update")

    @session.bookmark.on_bookmark
    def _on_bookmark(x: BookmarkState) -> None:
        x.values.update(build_state_snapshot())

    @session.bookmark.on_restore
    def _on_restore(x: RestoreState) -> None:
        apply_state_snapshot(x.values)

    @shinychat_chat.history.on_save
    def _on_history_save(values: dict[str, Any]) -> None:
        values.update(build_state_snapshot())

    @shinychat_chat.history.on_restore
    def _on_history_restore(values: dict[str, Any]) -> None:
        apply_state_snapshot(values)

    if len(table_states) == 1:
        only_state = next(iter(table_states.values()))
        return ServerValues(
            df=only_state.df,
            sql=only_state.sql,
            title=only_state.title,
            tables=table_states,
            client=chat,
            data_sources=data_sources,
            current_table=_current_table,
            chat=shinychat_chat,
        )

    primary_name = next(iter(table_states))
    primary_state = table_states[primary_name]
    table_list = ", ".join(f"'{n}'" for n in table_states)

    df_warned = False

    @reactive.calc
    def _multi_table_df() -> IntoFrameT:
        nonlocal df_warned
        if not df_warned:
            df_warned = True
            warn_multi_table_flat_accessor("df", primary_name, table_list)
        return primary_state.df()

    return ServerValues(
        df=_multi_table_df,
        sql=_MultiTableWarnReactive(primary_state.sql, "sql", primary_name, table_list),  # type: ignore[arg-type]
        title=_MultiTableWarnReactive(
            primary_state.title, "title", primary_name, table_list
        ),  # type: ignore[arg-type]
        tables=table_states,
        client=chat,
        data_sources=data_sources,
        current_table=_current_table,
        chat=shinychat_chat,
    )


class GreetWarning(Warning):
    """Warning raised when no greeting is provided to QueryChat."""


def restore_viz_widgets(
    executor: QueryExecutor,
    saved_widgets: list[VizWidgetEntry],
) -> list[VizWidgetEntry]:
    """Re-execute ggsql queries, register widgets, and return restored entries."""
    from ggsql import CachingReader, validate
    from shinywidgets import register_widget

    restored: list[VizWidgetEntry] = []
    if not saved_widgets:
        return restored

    # One reader for the whole restore pass: restored widgets often share a
    # base read, so the memo avoids re-executing it for each entry.
    reader = CachingReader(ExecutorReader(executor))

    for entry in saved_widgets:
        widget_id = entry["widget_id"]
        ggsql_str = entry["ggsql"]
        try:
            validate(ggsql_str)  # early syntax check; errors skip the entry
            spec = reader.execute(ggsql_str)
            altair_widget = AltairWidget.from_ggsql(spec, widget_id=widget_id)
            register_widget(widget_id, altair_widget.widget)
            restored.append(entry)
        except Exception:
            # If a query fails on restore (e.g. data changed), skip it.
            # The placeholder will remain empty but the rest of the chat restores.
            warnings.warn(
                f"Failed to restore visualization widget '{widget_id}' on bookmark restore.",
                stacklevel=2,
            )

    return restored
