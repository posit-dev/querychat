from __future__ import annotations

import html
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol, TypedDict, runtime_checkable

from chatlas import ContentToolResult, Tool
from htmltools import Tag, tags
from pydantic import Field
from shinychat.types import ToolResultDisplay

from ._data_dict import describe_table, is_restricted
from ._datasource import RESTRICTED_NOTE, ColumnMeta
from ._icons import bs_icon
from ._tool_names import (
    TOOL_LOOKUP_VALUES,
    TOOL_QUERY,
    TOOL_RESET_DASHBOARD,
    TOOL_UPDATE_DASHBOARD,
)
from ._utils import (
    df_to_html,
    querychat_tool_starts_open,
    read_prompt_template,
    truncate_error,
)
from ._viz_tools import tool_visualize

__all__ = [
    "GetSchemaResult",
    "tool_get_schema",
    "tool_lookup_values",
    "tool_query",
    "tool_reset_dashboard",
    "tool_update_dashboard",
    "tool_visualize",
]

if TYPE_CHECKING:
    from ._data_dict import DataDict
    from ._query_executor import QueryExecutor


LOOKUP_MAX_VALUES = 20
LOOKUP_MAX_CHARS = 200
QUERY_MAX_ROWS = 50

ResetDashboardCallback = Callable[[str], None]


class GetSchemaResult(ContentToolResult):
    """Tool result that carries schema text and structured column metadata for a single table."""

    table_name: str
    columns: list[ColumnMeta] = Field(default_factory=list)


def _get_schema_impl(
    data_dicts: list[DataDict],
    executor: QueryExecutor,
    table_names: list[str],
    categorical_threshold: int,
) -> Callable[[str], ContentToolResult]:
    def get_schema(table_name: str) -> ContentToolResult:
        if table_name not in table_names:
            available = ", ".join(table_names)
            error = f"Table '{table_name}' not found. Available: {available}"
            return ContentToolResult(value=error, error=Exception(error))

        description = describe_table(
            table_name, data_dicts, executor, categorical_threshold
        )
        columns = description.columns
        return GetSchemaResult(
            value=description.text,
            table_name=table_name,
            columns=columns,
            extra={
                "display": ToolResultDisplay(
                    label=table_name,
                    value_preview=f"{len(columns)} column"
                    f"{'' if len(columns) == 1 else 's'}",
                    html=_schema_table(columns),
                    show_request=False,
                    open=False,
                )
            },
        )

    return get_schema


def tool_get_schema(
    data_dicts: list[DataDict],
    executor: QueryExecutor,
    table_names: list[str],
    categorical_threshold: int,
) -> Tool:
    """
    Create a tool that retrieves full column details for a table.

    Parameters
    ----------
    data_dicts
        Data dictionaries with enriched column metadata. The first dict that
        covers a requested table is used; the executor fills in whatever it
        doesn't say.
    executor
        The query executor to use for schema introspection.
    table_names
        List of valid table names.
    categorical_threshold
        Maximum number of unique values before a text column is treated as
        free-form rather than categorical. Only applies to data frames and pins.

    Returns
    -------
    Tool
        A tool that can be registered with chatlas.

    """
    impl = _get_schema_impl(data_dicts, executor, table_names, categorical_threshold)
    description = read_prompt_template("tool-get-schema.md")
    impl.__doc__ = description
    return Tool.from_func(
        impl,
        name="querychat_get_schema",
        annotations={"title": "Fetch schemas"},
    )


def _schema_table(columns: list[ColumnMeta]) -> Tag:
    # Restricted columns are LLM-visible (annotated in the schema text) but
    # hidden from user-facing output per the data-dict spec.
    columns = [c for c in columns if c.display != "restricted"]
    headers = ("Column", "Type", "Range / Values", "Description", "Constraints")
    rows: list[Tag] = []

    for column in columns:
        type_cell = tags.span(column.sql_type)
        if column.units:
            type_cell.append(
                " ",
                tags.span(column.units, class_="text-body-secondary"),
            )

        range_values = ""
        if column.min_val is not None or column.max_val is not None:
            # Open-ended bounds (allowed by the data-dict spec) render as '?'
            lo = column.min_val if column.min_val is not None else "?"
            hi = column.max_val if column.max_val is not None else "?"
            range_values = f"{lo} to {hi}"
        elif column.categories:
            range_values = ", ".join(f"'{value}'" for value in column.categories)

        rows.append(
            tags.tr(
                tags.th(tags.code(column.name), scope="row"),
                tags.td(type_cell),
                tags.td(range_values),
                tags.td(column.description or ""),
                tags.td(", ".join(column.constraints)),
            )
        )

    return tags.div(
        tags.table(
            tags.thead(
                tags.tr(*(tags.th(header, scope="col") for header in headers)),
                class_="table-light",
            ),
            tags.tbody(*rows),
            class_="table table-sm table-hover align-middle mb-0",
        ),
        class_="table-responsive",
    )


def _lookup_values_impl(
    data_dicts: list[DataDict], executor: QueryExecutor, table_names: list[str]
) -> Callable[..., ContentToolResult]:
    """Create the implementation function for looking up a column's values."""

    def lookup_values(
        table_name: str, column: str, search: str | None = None
    ) -> ContentToolResult:
        if table_name not in table_names:
            available = ", ".join(table_names)
            error = f"Table '{table_name}' not found. Available: {available}"
            return ContentToolResult(value=error, error=Exception(error))

        try:
            metas = {meta.name: meta for meta in executor.get_column_metas(table_name)}
            if column not in metas:
                available = ", ".join(metas)
                error = f"Column '{column}' not found. Available: {available}"
                return ContentToolResult(value=error, error=Exception(error))
            value = _describe_column_values(executor, table_name, metas[column], search)
        except Exception as e:
            error = truncate_error(str(e))
            return ContentToolResult(value=error, error=Exception(error))

        shown = value
        if is_restricted(data_dicts, table_name, column):
            shown = "Values hidden because this column is restricted."
            value = f"{RESTRICTED_NOTE}\n{value}"

        return ContentToolResult(
            value=value,
            extra={
                "display": ToolResultDisplay(
                    label=column,
                    html=tags.p(shown, class_="mb-0"),
                    show_request=False,
                    open=False,
                )
            },
        )

    return lookup_values


def _describe_column_values(
    executor: QueryExecutor,
    table_name: str,
    column: ColumnMeta,
    search: str | None,
) -> str:
    name = column.name

    if column.kind == "text":
        # One extra value reveals whether there are more than we show
        values = executor.lookup_values(
            table_name, name, search=search, limit=LOOKUP_MAX_VALUES + 1
        )
        if not values:
            if search and search.strip():
                return (
                    f"No values contain '{search}'. Try a shorter or different "
                    "search term."
                )
            return f"Column '{name}' has no values."
        text = ", ".join(
            f"'{shorten_value(value)}'" for value in values[:LOOKUP_MAX_VALUES]
        )
        if len(values) > LOOKUP_MAX_VALUES:
            text += (
                f"\n(Only the first {LOOKUP_MAX_VALUES} values are shown. "
                "Use `search` to find others.)"
            )
        return text

    if column.kind in ("numeric", "date"):
        low, high = executor.lookup_range(table_name, name)
        if low is None:
            return f"Column '{name}' has no values."
        return f"Range: {low} to {high}"

    return f"Column '{name}' is {column.sql_type}, so there are no values to look up."


def shorten_value(value: str) -> str:
    """Cut long text, such as reviews, that would flood the LLM's context."""
    if len(value) <= LOOKUP_MAX_CHARS:
        return value
    return f"{value[:LOOKUP_MAX_CHARS]}… (cut short)"


def tool_lookup_values(
    data_dicts: list[DataDict], executor: QueryExecutor, table_names: list[str]
) -> Tool:
    """
    Create a tool that looks up the values in one column.

    Meant for chats without the query tool, where the model has no other way to
    find exact values that the schema doesn't list.

    Parameters
    ----------
    data_dicts
        Data dictionaries, used to keep restricted columns' values out of what
        the user sees.
    executor
        The query executor to look up values with.
    table_names
        List of valid table names.

    Returns
    -------
    Tool
        A tool that can be registered with chatlas.

    """
    impl = _lookup_values_impl(data_dicts, executor, table_names)
    impl.__doc__ = read_prompt_template("tool-lookup-values.md")
    return Tool.from_func(
        impl,
        name=TOOL_LOOKUP_VALUES,
        annotations={"title": "Look up values"},
    )


@runtime_checkable
class ReactiveString(Protocol):
    """Protocol for a reactive string value."""

    def set(self, value: str) -> Any: ...


@runtime_checkable
class ReactiveStringOrNone(Protocol):
    """Protocol for a reactive string (or None) value."""

    def set(self, value: str | None) -> Any: ...


class UpdateDashboardData(TypedDict):
    """
    Data passed to update_dashboard callback.

    This TypedDict defines the structure of data passed to the
    `tool_update_dashboard` callback function when the LLM requests an update to
    the dashboard's data based on a SQL query.

    Attributes
    ----------
    table
        The name of the table being filtered.
    query
        The SQL query string to execute for filtering/sorting the dashboard.
    title
        A descriptive title for the query, typically displayed in the UI.

    Examples
    --------
    ```python
    import pandas as pd
    from querychat import QueryChat
    from querychat.types import UpdateDashboardData


    def log_update(data: UpdateDashboardData):
        print(f"Table: {data['table']}")
        print(f"Executing: {data['query']}")
        print(f"Title: {data['title']}")


    df = pd.DataFrame({"a": [1, 2, 3], "b": [4, 5, 6]})
    qc = QueryChat(df, "my_data")
    client = qc.client(update_dashboard=log_update)
    ```

    """

    table: str
    query: str
    title: str


def _update_dashboard_impl(
    executor: QueryExecutor,
    table_names: list[str],
    update_fn: Callable[[UpdateDashboardData], None],
    *,
    has_tool_query: bool,
) -> Callable[[str, str, str], ContentToolResult]:
    """Create the implementation function for updating the dashboard."""

    def update_dashboard(table: str, query: str, title: str) -> ContentToolResult:
        error = None
        markdown = f"```sql\n{query}\n```"

        # Validate table exists
        if table not in table_names:
            available = ", ".join(table_names)
            error = f"Table '{table}' not found. Available: {available}"
            markdown += f"\n\n> Error: {error}"
            return ContentToolResult(value=markdown, error=Exception(error))

        try:
            # Test the query but don't execute it yet
            has_rows = executor.test_query(
                query, table_name=table, require_all_columns=True
            )

            # Add Apply Filter button
            button_html = f"""<button
                class="btn btn-outline-primary btn-sm float-end mt-3 querychat-update-dashboard-btn"
                data-table="{html.escape(table, quote=True)}"
                data-query="{html.escape(query, quote=True)}"
                data-title="{html.escape(title, quote=True)}">
                Apply Filter
            </button>"""

            # Call the callback with TypedDict data on success
            update_fn({"table": table, "query": query, "title": title})

        except Exception as e:
            error = truncate_error(str(e))
            markdown += f"\n\n> Error: {error}"
            return ContentToolResult(value=markdown, error=Exception(error))

        # Return ContentToolResult with display metadata
        return ContentToolResult(
            value=_dashboard_updated_message(
                has_rows=has_rows, has_tool_query=has_tool_query
            ),
            extra={
                "display": ToolResultDisplay(
                    markdown=markdown + f"\n\n{button_html}",
                    title=title,
                    show_request=False,
                    open=querychat_tool_starts_open("update"),
                    icon=bs_icon("funnel-fill"),
                ),
            },
        )

    return update_dashboard


def _dashboard_updated_message(*, has_rows: bool, has_tool_query: bool) -> str:
    if not has_rows:
        lookup_tool = TOOL_QUERY if has_tool_query else TOOL_LOOKUP_VALUES
        return (
            "Dashboard updated, but no rows matched. Check any text values with "
            f"`{lookup_tool}`. If the filter is correct, tell the user there are "
            "no matches."
        )
    if has_tool_query:
        return (
            f"Dashboard updated. Use `{TOOL_QUERY}` tool to review results, if needed."
        )
    return "Dashboard updated."


def tool_update_dashboard(
    executor: QueryExecutor,
    table_names: list[str],
    update_fn: Callable[[UpdateDashboardData], None],
    *,
    multi_table: bool = False,
    has_tool_query: bool = True,
) -> Tool:
    """
    Create a tool that modifies the data presented in the dashboard.

    Parameters
    ----------
    executor
        The query executor to validate queries against.
    table_names
        List of valid table names for validation.
    update_fn
        Callback function to call with UpdateDashboardData when update succeeds.
    multi_table
        Whether multiple tables are registered.
    has_tool_query
        Whether the chat also has the query tool. Decides which tool the model
        is told to check its results with.

    Returns
    -------
    Tool
        A tool that can be registered with chatlas.

    """
    impl = _update_dashboard_impl(
        executor, table_names, update_fn, has_tool_query=has_tool_query
    )

    description = read_prompt_template(
        "tool-update-dashboard.md",
        db_type=executor.get_db_type(),
        multi_table=multi_table,
        has_tool_query=has_tool_query,
    )
    impl.__doc__ = description

    return Tool.from_func(
        impl,
        name=TOOL_UPDATE_DASHBOARD,
        annotations={"title": "Update Dashboard"},
    )


def _reset_dashboard_impl(
    reset_fn: ResetDashboardCallback,
    table_names: list[str] | None,
) -> Callable[[str], ContentToolResult]:
    """Create the implementation function for resetting the dashboard."""

    def reset_dashboard(table: str) -> ContentToolResult:
        if table_names is not None and table not in table_names:
            available = ", ".join(table_names)
            error = f"Table '{table}' not found. Available: {available}"
            return ContentToolResult(
                value=error,
                error=Exception(error),
            )

        # Call the callback to reset
        reset_fn(table)

        # Add Reset Filter button
        button_html = f"""<button
            class="btn btn-outline-primary btn-sm float-end mt-3 querychat-update-dashboard-btn"
            data-table="{html.escape(table, quote=True)}"
            data-query=""
            data-title="">
            Reset Filter
        </button>"""

        # Return ContentToolResult with display metadata
        return ContentToolResult(
            value="The dashboard has been reset to show all data.",
            extra={
                "display": ToolResultDisplay(
                    markdown=button_html,
                    title=None,
                    show_request=False,
                    open=querychat_tool_starts_open("reset"),
                    icon=bs_icon("arrow-counterclockwise"),
                ),
            },
        )

    return reset_dashboard


def tool_reset_dashboard(
    reset_fn: ResetDashboardCallback,
    table_names: list[str] | None = None,
) -> Tool:
    """
    Create a tool that resets the dashboard to show all data.

    Parameters
    ----------
    reset_fn
        Callback function to call with table name when reset is requested.
    table_names
        Optional list of valid table names for validation.

    Returns
    -------
    Tool
        A tool that can be registered with chatlas.

    """
    impl = _reset_dashboard_impl(reset_fn, table_names)

    description = read_prompt_template("tool-reset-dashboard.md")
    impl.__doc__ = description

    return Tool.from_func(
        impl,
        name=TOOL_RESET_DASHBOARD,
        annotations={"title": "Reset Dashboard"},
    )


def _query_impl(executor: QueryExecutor) -> Callable[..., ContentToolResult]:
    """Create the implementation function for querying data."""

    def query(
        query: str,
        collapsed: bool | None = None,  # noqa: FBT001 (LLM tool parameter)
        _intent: str = "",
    ) -> ContentToolResult:
        error = None
        markdown = f"```sql\n{query}\n```"
        value = None

        try:
            # One extra row reveals whether there are more than we show
            result = executor.fetch_rows(query, QUERY_MAX_ROWS + 1)
            truncated = result.shape[0] > QUERY_MAX_ROWS
            result = result.head(QUERY_MAX_ROWS)

            value = result.rows(named=True)
            if truncated:
                value = {
                    "rows": value,
                    "note": f"Only the first {QUERY_MAX_ROWS} rows are shown, but "
                    "more matched. Aggregate or filter in SQL instead of relying "
                    "on these rows.",
                }

            tbl_html = df_to_html(
                result,
                maxrows=5,
                more_than=QUERY_MAX_ROWS if truncated else None,
            )
            markdown += "\n\n" + str(tbl_html)

        except Exception as e:
            error = truncate_error(str(e))
            markdown += f"\n\n> Error: {error}"
            return ContentToolResult(value=markdown, error=Exception(error))

        # Return ContentToolResult with display metadata
        return ContentToolResult(
            value=value,
            extra={
                "display": ToolResultDisplay(
                    markdown=markdown,
                    show_request=False,
                    open=(not collapsed)
                    if collapsed is not None
                    else querychat_tool_starts_open("query"),
                    icon=bs_icon("table"),
                ),
            },
        )

    return query


def tool_query(executor: QueryExecutor, *, multi_table: bool = False) -> Tool:
    """
    Create a tool that performs a SQL query on the data.

    Parameters
    ----------
    executor
        The query executor to use for running queries.
    multi_table
        Whether multiple tables are registered. When True, multi-table
        query guidance is included in the tool description.

    Returns
    -------
    Tool
        A tool that can be registered with chatlas.

    """
    impl = _query_impl(executor)

    description = read_prompt_template(
        "tool-query.md",
        db_type=executor.get_db_type(),
        multi_table=multi_table,
    )
    impl.__doc__ = description

    return Tool.from_func(
        impl,
        name=TOOL_QUERY,
        annotations={"title": "Query Data"},
    )
