"""Tests for tool functions and utilities."""

import re
import warnings

import narwhals.stable.v1 as nw
import pandas as pd
import polars as pl
import pytest
from htmltools import Tag
from querychat._data_dict import ColumnSpec, DataDict, TableSpec
from querychat._datasource import ColumnMeta, DataFrameSource
from querychat._query_executor import DataSourceExecutor
from querychat._utils import querychat_tool_starts_open
from querychat.tools import (
    GetSchemaResult,
    UpdateDashboardData,
    _get_schema_impl,
    _query_impl,
    tool_get_schema,
    tool_reset_dashboard,
    tool_update_dashboard,
)


@pytest.fixture
def data_source():
    df = nw.from_native(pd.DataFrame({"x": [1, 2, 3], "y": [4, 5, 6]}))
    return DataFrameSource(df, "test_table")


@pytest.fixture
def executor(data_source):
    return DataSourceExecutor({"test_table": data_source})


class TestQueryCollapsedParameter:
    """Tests for the query tool's collapsed parameter."""

    def test_collapsed_true_sets_open_false(self, executor, monkeypatch):
        monkeypatch.delenv("QUERYCHAT_TOOL_DETAILS", raising=False)
        query_fn = _query_impl(executor)
        result = query_fn("SELECT * FROM test_table", collapsed=True)
        assert result.extra["display"].open is False

    def test_collapsed_false_sets_open_true(self, executor, monkeypatch):
        monkeypatch.delenv("QUERYCHAT_TOOL_DETAILS", raising=False)
        query_fn = _query_impl(executor)
        result = query_fn("SELECT * FROM test_table", collapsed=False)
        assert result.extra["display"].open is True

    def test_collapsed_none_falls_back_to_default(self, executor, monkeypatch):
        monkeypatch.delenv("QUERYCHAT_TOOL_DETAILS", raising=False)
        query_fn = _query_impl(executor)
        result = query_fn("SELECT * FROM test_table")
        assert result.extra["display"].open is False  # default for query

    def test_collapsed_overrides_env_expanded(self, executor, monkeypatch):
        monkeypatch.setenv("QUERYCHAT_TOOL_DETAILS", "expanded")
        query_fn = _query_impl(executor)
        result = query_fn("SELECT * FROM test_table", collapsed=True)
        assert result.extra["display"].open is False

    def test_collapsed_overrides_env_collapsed(self, executor, monkeypatch):
        monkeypatch.setenv("QUERYCHAT_TOOL_DETAILS", "collapsed")
        query_fn = _query_impl(executor)
        result = query_fn("SELECT * FROM test_table", collapsed=False)
        assert result.extra["display"].open is True


def test_querychat_tool_starts_open_default_behavior(monkeypatch):
    """Test default behavior when no setting is provided."""
    monkeypatch.delenv("QUERYCHAT_TOOL_DETAILS", raising=False)

    assert querychat_tool_starts_open("query") is False
    assert querychat_tool_starts_open("update") is True
    assert querychat_tool_starts_open("reset") is False
    assert querychat_tool_starts_open("visualize") is True


def test_querychat_tool_starts_open_expanded(monkeypatch):
    """Test 'expanded' setting."""
    monkeypatch.setenv("QUERYCHAT_TOOL_DETAILS", "expanded")

    assert querychat_tool_starts_open("query") is True
    assert querychat_tool_starts_open("update") is True
    assert querychat_tool_starts_open("reset") is True
    assert querychat_tool_starts_open("visualize") is True


def test_querychat_tool_starts_open_collapsed(monkeypatch):
    """Test 'collapsed' setting."""
    monkeypatch.setenv("QUERYCHAT_TOOL_DETAILS", "collapsed")

    assert querychat_tool_starts_open("query") is False
    assert querychat_tool_starts_open("update") is False
    assert querychat_tool_starts_open("reset") is False
    assert querychat_tool_starts_open("visualize") is False


def test_querychat_tool_starts_open_default_setting(monkeypatch):
    """Test 'default' setting."""
    monkeypatch.setenv("QUERYCHAT_TOOL_DETAILS", "default")

    assert querychat_tool_starts_open("query") is False
    assert querychat_tool_starts_open("update") is True
    assert querychat_tool_starts_open("reset") is False
    assert querychat_tool_starts_open("visualize") is True


def test_querychat_tool_starts_open_case_insensitive(monkeypatch):
    """Test that setting is case-insensitive."""
    monkeypatch.setenv("QUERYCHAT_TOOL_DETAILS", "EXPANDED")
    assert querychat_tool_starts_open("query") is True

    monkeypatch.setenv("QUERYCHAT_TOOL_DETAILS", "Collapsed")
    assert querychat_tool_starts_open("query") is False

    monkeypatch.setenv("QUERYCHAT_TOOL_DETAILS", "DeFaUlT")
    assert querychat_tool_starts_open("query") is False


def test_querychat_tool_starts_open_invalid_setting(monkeypatch):
    """Test warning on invalid setting."""
    monkeypatch.setenv("QUERYCHAT_TOOL_DETAILS", "invalid")

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        result = querychat_tool_starts_open("query")

        assert len(w) == 1
        assert "Invalid value" in str(w[0].message)
        assert result is False  # Falls back to default behavior


def test_update_dashboard_data_has_table_field():
    """Test that UpdateDashboardData includes table field."""
    # TypedDict should have table as a key
    assert "table" in UpdateDashboardData.__annotations__


def test_reset_dashboard_accepts_table_parameter():
    """Test that reset_dashboard tool accepts table parameter."""
    reset_tables = []

    def callback(table: str):
        reset_tables.append(table)

    tool = tool_reset_dashboard(callback, ["orders"])

    # The tool function should accept table parameter
    tool.func(table="orders")

    assert reset_tables == ["orders"]


def test_reset_dashboard_rejects_unknown_table():
    """Reset dashboard should fail fast for an unknown table name."""
    reset_tables = []

    def callback(table: str):
        reset_tables.append(table)

    tool = tool_reset_dashboard(callback, ["orders"])

    result = tool.func(table="customers")

    assert reset_tables == []
    assert result.error is not None
    assert "Table 'customers' not found" in str(result.error)


def test_reset_dashboard_without_table_names_preserves_legacy_signature():
    """Public helper should still work without passing table_names."""
    reset_tables = []

    def callback(table: str):
        reset_tables.append(table)

    tool = tool_reset_dashboard(callback)

    tool.func(table="customers")

    assert reset_tables == ["customers"]


def _make_executor_and_table(
    df: pl.DataFrame, table_name: str
) -> tuple[DataSourceExecutor, list[str]]:
    source = DataFrameSource(nw.from_native(df), table_name)
    executor = DataSourceExecutor({table_name: source})
    return executor, [table_name]


def test_get_schema_tool_preserves_metadata_for_model_and_display() -> None:
    dd = DataDict(
        tables=[
            TableSpec(
                name="orders",
                columns=[
                    ColumnSpec(
                        name="amount",
                        description="Gross <amount> & tax",
                        units="USD",
                        constraints=[">= 0", "required"],
                        range=[0, 100],
                    ),
                    ColumnSpec(
                        name="status",
                        values=["pending", "shipped & paid"],
                    ),
                ],
            )
        ],
    )
    df = pl.DataFrame(
        {
            "amount": [10, 20],
            "status": ["pending", "shipped & paid"],
        }
    )
    executor, table_names = _make_executor_and_table(df, "orders")
    fn = _get_schema_impl([dd], executor, table_names, categorical_threshold=10)

    result = fn("orders")

    assert isinstance(result, GetSchemaResult)
    assert result.value == (
        "Table: orders\n"
        "Columns:\n"
        "- amount (INTEGER) [USD]\n"
        "  Description: Gross <amount> & tax\n"
        "  Constraints: >= 0, required\n"
        "  Range: 0 to 100\n"
        "- status (TEXT)\n"
        "  Categorical values: 'pending', 'shipped & paid'"
    )
    assert all(isinstance(column, ColumnMeta) for column in result.columns)
    assert [column.name for column in result.columns] == ["amount", "status"]

    assert result.extra is not None
    display = result.extra["display"]
    assert isinstance(display.html, Tag)
    rendered = display.html.render()["html"]
    expected_headers = (
        "Column",
        "Type",
        "Range / Values",
        "Description",
        "Constraints",
    )
    header_positions = [
        rendered.index(f'<th scope="col">{header}</th>') for header in expected_headers
    ]
    amount_cell_positions = [
        rendered.index(content)
        for content in (
            "<code>amount</code>",
            "<span>INTEGER ",
            "<td>0 to 100</td>",
            "<td>Gross &lt;amount&gt; &amp; tax</td>",
            "<td>&gt;= 0, required</td>",
        )
    ]
    assert header_positions == sorted(header_positions)
    assert amount_cell_positions == sorted(amount_cell_positions)
    assert "Gross &lt;amount&gt; &amp; tax" in rendered
    assert '<span class="text-body-secondary">USD</span>' in rendered
    assert "&gt;= 0, required" in rendered
    assert "<td>0 to 100</td>" in rendered
    assert "'pending', 'shipped &amp; paid'" in rendered


def test_get_schema_impl_without_data_dict() -> None:
    df = pl.DataFrame({"amount": [10, 20, 30]})
    executor, table_names = _make_executor_and_table(df, "orders")
    fn = _get_schema_impl([], executor, table_names, categorical_threshold=10)
    result = fn("orders")
    assert "amount" in str(result.value)


def test_get_schema_impl_unknown_table_returns_error() -> None:
    df = pl.DataFrame({"amount": [1]})
    executor, table_names = _make_executor_and_table(df, "orders")
    fn = _get_schema_impl([], executor, table_names, categorical_threshold=10)
    result = fn("nonexistent")
    assert result.error is not None
    assert "nonexistent" in str(result.error)


def test_get_schema_tool_uses_native_display() -> None:
    df = pl.DataFrame(
        {
            "order_id": [1, 2],
            "status": ["pending", "shipped"],
        }
    )
    executor, table_names = _make_executor_and_table(df, "orders")
    tool = tool_get_schema([], executor, table_names, categorical_threshold=10)

    result = tool.func(table_name="orders")
    display = result.extra["display"]

    assert tool.annotations is not None
    assert tool.annotations["title"] == "Fetch schemas"
    assert display.label == "orders"
    assert display.value_preview == "2 columns"
    assert display.show_request is False
    assert display.open is False
    assert isinstance(display.html, Tag)

    html = display.html.render()["html"]
    assert '<div class="table-responsive">' in html
    assert '<table class="table table-sm table-hover align-middle mb-0">' in html
    assert '<thead class="table-light">' in html
    for header in ("Column", "Type", "Range / Values", "Description", "Constraints"):
        assert f'<th scope="col">{header}</th>' in html
    assert re.search(
        r'<th scope="row">\s*<code>order_id</code>\s*</th>',
        html,
    )
    assert "INTEGER" in html


def test_get_schema_tool_uses_singular_column_preview() -> None:
    df = pl.DataFrame({"order_id": [1]})
    executor, table_names = _make_executor_and_table(df, "orders")
    tool = tool_get_schema([], executor, table_names, categorical_threshold=10)

    result = tool.func(table_name="orders")

    assert result.extra["display"].value_preview == "1 column"


def test_schema_card_shows_open_ended_range() -> None:
    from querychat.tools import _schema_table

    cols = [
        ColumnMeta(name="a", sql_type="INTEGER", kind="numeric", min_val=0),
        ColumnMeta(name="b", sql_type="INTEGER", kind="numeric", max_val=100),
    ]
    html = str(_schema_table(cols))
    assert "0 to ?" in html
    assert "? to 100" in html


def test_schema_card_hides_restricted_columns() -> None:
    from querychat.tools import _schema_table

    cols = [
        ColumnMeta(name="id", sql_type="INTEGER", kind="numeric"),
        ColumnMeta(name="ssn", sql_type="STRING", kind="text", display="restricted"),
    ]
    html = str(_schema_table(cols))
    assert "id" in html
    assert "ssn" not in html


def test_get_schema_includes_table_constraints() -> None:
    df = pl.DataFrame({"amount": [1, 2]})
    executor, table_names = _make_executor_and_table(df, "orders")
    dd = DataDict(
        tables=[
            TableSpec(
                name="orders",
                constraints=[{"assert": "amount >= 0", "description": "Non-negative"}],
            )
        ],
    )
    tool = tool_get_schema([dd], executor, table_names, categorical_threshold=10)
    result = tool.func(table_name="orders")
    assert "Table constraints:" in result.value
    assert "- amount >= 0 (Non-negative)" in result.value


NO_ROWS = (
    "Dashboard updated, but no rows matched. Check any text values with `{}`. "
    "If the filter is correct, tell the user there are no matches."
)


@pytest.mark.parametrize(
    ("condition", "has_tool_query", "expected"),
    [
        (
            "x = 1",
            True,
            "Dashboard updated. Use `querychat_query` tool to review results, if needed.",
        ),
        ("x = 1", False, "Dashboard updated."),
        ("x = 99", True, NO_ROWS.format("querychat_query")),
        ("x = 99", False, NO_ROWS.format("querychat_lookup_values")),
    ],
)
def test_update_dashboard_reports_whether_rows_matched(
    executor, condition, has_tool_query, expected
):
    updates: list[UpdateDashboardData] = []
    tool = tool_update_dashboard(
        executor, ["test_table"], updates.append, has_tool_query=has_tool_query
    )
    assert ("querychat_query" in (tool.func.__doc__ or "")) is has_tool_query

    query = f"SELECT * FROM test_table WHERE {condition}"
    result = tool.func(table="test_table", query=query, title="t")

    assert result.value == expected
    assert result.error is None
    assert updates == [{"table": "test_table", "query": query, "title": "t"}]


@pytest.mark.parametrize(("n", "truncated"), [(0, False), (50, False), (51, True)])
def test_query_tool_caps_rows(n, truncated):
    executor, _ = _make_executor_and_table(pl.DataFrame({"x": range(60)}), "t")

    result = _query_impl(executor)(f"SELECT x FROM t WHERE x < {n} ORDER BY x")

    markdown = result.extra["display"].markdown
    rows = [{"x": i} for i in range(min(n, 50))]
    if truncated:
        assert result.value == {
            "rows": rows,
            "note": "Only the first 50 rows are shown, but more matched. "
            "Aggregate or filter in SQL instead of relying on these rows.",
        }
        assert "Showing 5 of more than 50 rows" in markdown
    else:
        assert result.value == rows
        assert "more than" not in markdown
    assert len(executor.execute_query("SELECT * FROM t")) == 60
