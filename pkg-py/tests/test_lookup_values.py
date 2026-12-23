"""Tests for looking up column values, and for the data source methods behind it."""

import datetime as dt

import duckdb
import ibis
import narwhals.stable.v1 as nw
import pandas as pd
import polars as pl
import pytest
from querychat import QueryChat
from querychat._data_dict import ColumnSpec, DataDict, TableSpec
from querychat._datasource import (
    ColumnMeta,
    DataFrameSource,
    DataSource,
    IbisSource,
    PolarsLazySource,
    SQLAlchemySource,
    format_schema,
)
from querychat._query_executor import (
    DataSourceExecutor,
    DuckDBExecutor,
    PolarsSQLExecutor,
)
from querychat._querychat_core import format_tool_result
from querychat._tool_names import TOOL_LOOKUP_VALUES
from querychat.tools import tool_lookup_values
from querychat.types import MissingColumnsError
from sqlalchemy import create_engine

from .conftest import skip_ibis_duckdb2

NAMES = ["50% off", "50 off", "O'Brien", "a_b", "aXb", None, "50% off"]
DISTINCT_NAMES = {"50% off", "50 off", "O'Brien", "a_b", "aXb"}


class CustomSource(DataSource[pl.DataFrame]):
    """Implements only the methods a DataSource is required to have."""

    def __init__(self, df: pl.DataFrame, table_name: str):
        self.table_name = table_name
        self._df = df
        self._conn = duckdb.connect()
        self._conn.register(table_name, df)

    def get_db_type(self) -> str:
        return "DuckDB"

    def get_column_metas(self) -> list[ColumnMeta]:
        return [
            ColumnMeta("Order Name", "TEXT", "text"),
            ColumnMeta("n", "INTEGER", "numeric"),
            ColumnMeta("d", "DATE", "date"),
        ]

    def get_schema(self, *, categorical_threshold: int) -> str:
        return format_schema(self.table_name, self.get_column_metas())

    def execute_query(self, query: str) -> pl.DataFrame:
        return self._conn.sql(query).pl()

    def test_query(
        self, query: str, *, require_all_columns: bool = False
    ) -> pl.DataFrame:
        result = self.execute_query(query).head(1)
        if require_all_columns and set(self._df.columns) - set(result.columns):
            raise MissingColumnsError("missing")
        return result

    def get_data(self) -> pl.DataFrame:
        return self._df

    def cleanup(self) -> None:
        self._conn.close()


def orders() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "Order Name": NAMES,
            "n": range(1, 8),
            "d": [dt.date(2024, 1, day) for day in range(1, 8)],
        }
    )


def dataframe_source(df: pl.DataFrame) -> DataSource:
    return DataFrameSource(nw.from_native(df), "t")


def make_source(kind: str) -> DataSource:
    df = orders()
    if kind == "dataframe":
        return dataframe_source(df)
    if kind == "sqlalchemy":
        engine = create_engine("sqlite://")
        df.to_pandas().to_sql("t", engine, index=False)
        return SQLAlchemySource(engine, "t")
    if kind == "ibis":
        conn = ibis.duckdb.connect()
        conn.create_table("t", df.to_arrow())
        return IbisSource(conn.table("t"), "t")
    if kind == "polars":
        return PolarsLazySource(nw.from_native(df.lazy()), "t")
    return CustomSource(df, "t")


@pytest.fixture(
    params=[
        "dataframe",
        "sqlalchemy",
        pytest.param("ibis", marks=skip_ibis_duckdb2),
        "polars",
        "custom",
    ]
)
def source(request):
    return make_source(request.param)


def other_table() -> pl.DataFrame:
    return pl.DataFrame({"x": [1]})


@pytest.fixture(params=["single", "duckdb", "polars"])
def executor(request):
    if request.param == "single":
        return DataSourceExecutor({"t": dataframe_source(orders())})
    if request.param == "duckdb":
        return DuckDBExecutor(
            {
                "t": DataFrameSource(nw.from_native(orders()), "t"),
                "other": DataFrameSource(nw.from_native(other_table()), "other"),
            }
        )
    return PolarsSQLExecutor(
        {
            "t": PolarsLazySource(nw.from_native(orders().lazy()), "t"),
            "other": PolarsLazySource(nw.from_native(other_table().lazy()), "other"),
        }
    )


class TestSources:
    def test_values_are_distinct_and_non_null(self, source):
        values = source.lookup_values("Order Name", limit=20)
        assert len(values) == 5
        assert set(values) == DISTINCT_NAMES

    @pytest.mark.parametrize(
        ("search", "expected"),
        [
            ("50%", {"50% off"}),
            ("A_B", {"a_b"}),
            ("o'b", {"O'Brien"}),
            ("OFF 50", {"50 off", "50% off"}),
            ("  ", DISTINCT_NAMES),
            ("zzz", set()),
        ],
    )
    def test_search_is_literal_and_ignores_case(self, source, search, expected):
        values = source.lookup_values("Order Name", search=search, limit=20)
        assert set(values) == expected

    def test_limit(self, source):
        assert len(source.lookup_values("Order Name", limit=2)) == 2

    def test_range(self, source):
        assert source.lookup_range("n") == (1, 7)

    def test_fetch_rows_keeps_order(self, source):
        result = source.fetch_rows("SELECT n FROM t ORDER BY n DESC", 3)
        assert [row[0] for row in result.rows()] == [7, 6, 5]

    def test_query_has_rows(self, source):
        assert source.query_has_rows("SELECT * FROM t WHERE n = 1")
        assert not source.query_has_rows("SELECT * FROM t WHERE 1 = 0")
        assert source.query_has_rows("SELECT * FROM t WHERE n = 1 -- note")
        assert source.query_has_rows("SELECT * FROM t LIMIT 2")
        with pytest.raises(MissingColumnsError):
            source.query_has_rows("SELECT n FROM t", require_all_columns=True)


class TestExecutors:
    def test_lookups(self, executor):
        assert executor.lookup_values("t", "Order Name", search="a_b", limit=5) == [
            "a_b"
        ]
        assert executor.lookup_range("t", "n") == (1, 7)

    def test_fetch_rows(self, executor):
        result = executor.fetch_rows("SELECT n FROM t ORDER BY n DESC", 2)
        assert result.rows() == [(7,), (6,)]

    def test_test_query_returns_whether_rows_matched(self, executor):
        def matches(query):
            return executor.test_query(query, table_name="t", require_all_columns=True)

        assert matches("SELECT * FROM t WHERE n = 1") is True
        assert matches("SELECT * FROM t WHERE 1 = 0") is False
        assert matches("SELECT * FROM t WHERE n = 1 -- note") is True
        assert matches("SELECT * FROM t LIMIT 2") is True
        with pytest.raises(MissingColumnsError):
            matches("SELECT n FROM t")


def test_categorical_lazyframe_columns_can_be_looked_up():
    lf = pl.LazyFrame({"g": ["b", "a", "b"]}, schema={"g": pl.Categorical})
    source = PolarsLazySource(nw.from_native(lf), "t")
    assert source.get_column_metas()[0].kind == "text"
    assert source.lookup_values("g", limit=20) == ["a", "b"]


def test_pandas_categorical_columns_can_be_looked_up():
    df = pd.DataFrame({"job": pd.Categorical(["Cook", "Printer"])})
    source = DataFrameSource(nw.from_native(df), "t")
    assert "Categorical values: 'Cook', 'Printer'" in source.get_schema(
        categorical_threshold=20
    )
    assert source.lookup_values("job", search="print", limit=5) == ["Printer"]


class TestTool:
    @staticmethod
    def lookup(df: pl.DataFrame, column: str, **kwargs):
        executor = DataSourceExecutor({"t": dataframe_source(df)})
        return tool_lookup_values([], executor, ["t"]).func(
            table_name="t", column=column, **kwargs
        )

    def test_text_column_lists_values(self):
        result = self.lookup(pl.DataFrame({"x": ["b", "c", "a"]}), "x")
        assert result.value == "'a', 'b', 'c'"

    def test_more_than_limit_suggests_search(self):
        df = pl.DataFrame({"x": [f"v{i:02}" for i in range(21)]})
        values, note = self.lookup(df, "x").value.split("\n")
        assert len(values.split(", ")) == 20
        assert note == (
            "(Only the first 20 values are shown. Use `search` to find others.)"
        )

    def test_exactly_the_limit_has_no_note(self):
        df = pl.DataFrame({"x": [f"v{i:02}" for i in range(20)]})
        assert "Only the first" not in self.lookup(df, "x").value

    def test_long_values_are_cut_short(self):
        df = pl.DataFrame({"review": ["x" * 5000]})
        assert len(self.lookup(df, "review").value) < 250

    def test_no_match(self):
        result = self.lookup(pl.DataFrame({"x": ["a"]}), "x", search="zzz")
        assert result.value == (
            "No values contain 'zzz'. Try a shorter or different search term."
        )

    def test_numeric_and_date_range(self):
        assert self.lookup(orders(), "n").value == "Range: 1 to 7"
        assert self.lookup(orders(), "d").value == "Range: 2024-01-01 to 2024-01-07"

    @pytest.mark.parametrize("dtype", [pl.String, pl.Int64, pl.Date])
    @pytest.mark.parametrize("to_native", [lambda df: df, lambda df: df.to_pandas()])
    def test_empty_column(self, dtype, to_native):
        df = pl.DataFrame({"x": [None, None]}, schema={"x": dtype})
        source = DataFrameSource(nw.from_native(to_native(df)), "t")
        # pandas drops the type of an all-null column, so state it
        source.get_column_metas = lambda: [
            ColumnMeta(
                "x",
                "X",
                {pl.String: "text", pl.Int64: "numeric", pl.Date: "date"}[dtype],
            )
        ]
        tool = tool_lookup_values([], DataSourceExecutor({"t": source}), ["t"])
        result = tool.func(table_name="t", column="x")
        assert result.value == "Column 'x' has no values."

    def test_other_type(self):
        result = self.lookup(pl.DataFrame({"flag": [True]}), "flag")
        assert result.value == (
            "Column 'flag' is BOOLEAN, so there are no values to look up."
        )

    def test_unknown_table_and_column(self):
        executor = DataSourceExecutor({"t": dataframe_source(orders())})
        tool = tool_lookup_values([], executor, ["t"])

        result = tool.func(table_name="nope", column="n")
        assert "Table 'nope' not found. Available: t" in str(result.error)

        result = tool.func(table_name="t", column="nope")
        assert "Column 'nope' not found. Available: Order Name, n, d" in str(
            result.error
        )

    def test_database_error_is_returned_to_the_model(self, monkeypatch):
        def fail(*args, **kwargs):
            raise RuntimeError("timeout")

        executor = DataSourceExecutor({"t": dataframe_source(orders())})
        monkeypatch.setattr(executor, "lookup_values", fail)
        result = tool_lookup_values([], executor, ["t"]).func(
            table_name="t", column="Order Name"
        )
        assert "timeout" in str(result.error)

    @pytest.mark.parametrize(
        ("tools", "expected"),
        [
            (("filter", "query"), False),
            (("filter",), True),
            (("visualize",), True),
            (("filter", "visualize"), True),
            (None, False),
        ],
    )
    def test_registered_only_without_query_tool(self, monkeypatch, tools, expected):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-dummy")
        client = QueryChat(orders(), "t").client(tools=tools)
        names = [tool.name for tool in client.get_tools()]
        assert (TOOL_LOOKUP_VALUES in names) is expected


def test_restricted_values_are_hidden_from_the_user():
    dd = DataDict(
        tables=[
            TableSpec(
                name="t",
                columns=[ColumnSpec(name="Order Name", display="restricted")],
            )
        ]
    )
    executor = DataSourceExecutor({"t": make_source("dataframe")})
    tool = tool_lookup_values([dd], executor, ["t"])

    result = tool.func(table_name="t", column="Order Name", search="brien")
    assert "do not display" in result.value
    assert "'O'Brien'" in result.value
    assert "Brien" not in str(result.extra["display"].html)
    # What Streamlit, Gradio, and Dash show
    assert "Values hidden" in format_tool_result(result)
    assert "Brien" not in format_tool_result(result)

    result = tool.func(table_name="t", column="n")
    assert result.value == "Range: 1 to 7"
    assert "1 to 7" in str(result.extra["display"].html)
