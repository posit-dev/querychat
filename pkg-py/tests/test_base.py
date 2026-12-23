"""Tests for QueryChatBase and normalization functions."""

import os
import warnings
from pathlib import Path
from typing import Any
from unittest.mock import patch

import chatlas
import narwhals.stable.v1 as nw
import pandas as pd
import polars as pl
import pytest
from querychat._data_dict import DataDict, TableSpec
from querychat._datasource import DataFrameSource, SQLAlchemySource
from querychat._querychat_base import (
    QueryChatBase,
    create_client,
    normalize_data_source,
    normalize_tools,
    resolve_client,
)
from querychat._shiny import QueryChat
from querychat._utils import MISSING
from sqlalchemy import create_engine, text

from .conftest import xfail_ibis_duckdb2


@pytest.fixture(autouse=True)
def set_dummy_api_key():
    old_api_key = os.environ.get("OPENAI_API_KEY")
    os.environ["OPENAI_API_KEY"] = "sk-dummy-api-key-for-testing"
    yield
    if old_api_key is not None:
        os.environ["OPENAI_API_KEY"] = old_api_key
    else:
        del os.environ["OPENAI_API_KEY"]


@pytest.fixture
def sample_df():
    pdf = pd.DataFrame(
        {
            "id": [1, 2, 3],
            "name": ["Alice", "Bob", "Charlie"],
            "age": [25, 30, 35],
        },
    )
    return nw.from_native(pdf)


@pytest.fixture
def sqlite_engine():
    engine = create_engine("sqlite:///:memory:")
    with engine.connect() as conn:
        conn.execute(
            text(
                """
            CREATE TABLE test_table (
                id INTEGER PRIMARY KEY,
                name TEXT,
                age INTEGER
            )
        """
            )
        )
        conn.execute(
            text("INSERT INTO test_table VALUES (1, 'Alice', 25), (2, 'Bob', 30)")
        )
        conn.commit()
    return engine


class TestNormalizeDataSource:
    def test_with_dataframe(self, sample_df):
        result = normalize_data_source(sample_df, "my_table")
        assert isinstance(result, DataFrameSource)
        assert result.table_name == "my_table"

    def test_with_sqlalchemy_engine(self, sqlite_engine):
        result = normalize_data_source(sqlite_engine, "test_table")
        assert isinstance(result, SQLAlchemySource)
        assert result.table_name == "test_table"

    def test_with_existing_datasource(self, sample_df):
        existing = DataFrameSource(sample_df, "original_table")
        result = normalize_data_source(existing, "ignored_table")
        assert result is existing
        assert result.table_name == "original_table"

    def test_with_empty_dataframe(self):
        empty_pdf = pd.DataFrame({"col1": [], "col2": []})
        empty_df = nw.from_native(empty_pdf)
        result = normalize_data_source(empty_df, "empty_table")
        assert isinstance(result, DataFrameSource)
        assert result.table_name == "empty_table"
        # Should still be able to get schema
        schema = result.get_schema(categorical_threshold=10)
        assert "col1" in schema
        assert "col2" in schema

    def test_with_special_column_names(self):
        pdf = pd.DataFrame(
            {
                "column with spaces": [1, 2],
                "column-with-dashes": [3, 4],
                "column.with.dots": [5, 6],
            }
        )
        df = nw.from_native(pdf)
        result = normalize_data_source(df, "special_cols")
        assert isinstance(result, DataFrameSource)
        schema = result.get_schema(categorical_threshold=10)
        assert "column with spaces" in schema
        assert "column-with-dashes" in schema
        assert "column.with.dots" in schema


class TestResolveClient:
    def test_with_none_uses_default(self):
        result = resolve_client(None)
        assert isinstance(result, chatlas.Chat)

    def test_with_string_provider(self):
        result = resolve_client("openai")
        assert isinstance(result, chatlas.Chat)

    def test_with_chat_instance(self):
        chat = chatlas.ChatOpenAI()
        result = resolve_client(chat)
        assert result is chat

    def test_respects_env_variable(self, monkeypatch):
        monkeypatch.setenv("QUERYCHAT_CLIENT", "openai")
        result = resolve_client(None)
        assert isinstance(result, chatlas.Chat)

    def test_with_invalid_provider_raises(self):
        with pytest.raises(ValueError, match="is not a known chatlas provider"):
            resolve_client("not_a_real_provider_xyz123")


class TestCreateClient:
    def test_clones_chat(self):
        chat = chatlas.ChatOpenAI()
        result = create_client(chat)
        assert isinstance(result, chatlas.Chat)
        assert result is not chat
        assert len(result.get_turns()) == 0


class TestNormalizeTools:
    def test_with_none_returns_none(self):
        assert normalize_tools(None, default=("update",)) is None

    def test_with_empty_tuple_returns_none(self):
        assert normalize_tools((), default=("update",)) is None

    def test_with_missing_returns_default(self):
        result = normalize_tools(MISSING, default=("update", "query"))
        assert result == {"update", "query"}

    def test_with_string_returns_tuple(self):
        result = normalize_tools("update", default=None)
        assert result == {"update"}

    def test_with_tuple_returns_same(self):
        result = normalize_tools(("update", "query"), default=None)
        assert result == {"update", "query"}

    def test_with_list_returns_tuple(self):
        tools_list: Any = ["update", "query"]
        result = normalize_tools(tools_list, default=None)
        assert result == {"update", "query"}

    def test_filter_normalized_to_update(self):
        result = normalize_tools("filter", default=None)
        assert result == {"update"}

    def test_filter_query_normalized(self):
        result = normalize_tools(("filter", "query"), default=None)
        assert result == {"update", "query"}

    def test_filter_and_update_deduplicated(self):
        result = normalize_tools(("filter", "update", "query"), default=None)
        assert result == {"update", "query"}


class TestQueryChatBase:
    def test_init_no_args(self):
        qc = QueryChatBase()
        assert qc.table_names() == []

    def test_init_no_args_then_add_table(self, sample_df):
        qc = QueryChatBase()
        qc.add_table(sample_df, "test_table")
        assert qc.table_names() == ["test_table"]

    def test_init_with_dataframe(self, sample_df):
        qc = QueryChatBase(sample_df, "test_table")
        assert isinstance(qc._data_sources["test_table"], DataFrameSource)
        assert qc.tools == {"update", "query", "visualize"}

    def test_init_with_custom_greeting(self, sample_df):
        qc = QueryChatBase(sample_df, "test_table", greeting="Hello!")
        assert qc.greeting == "Hello!"

    def test_init_with_tools_none(self, sample_df):
        qc = QueryChatBase(sample_df, "test_table", tools=None)
        assert qc.tools is None

    def test_init_with_single_tool(self, sample_df):
        qc = QueryChatBase(sample_df, "test_table", tools="query")
        assert qc.tools == {"query"}

    def test_invalid_table_name_raises(self, sample_df):
        with pytest.raises(ValueError, match="Table name must begin with a letter"):
            QueryChatBase(sample_df, "123_invalid")

        with pytest.raises(ValueError, match="Table name must begin with a letter"):
            QueryChatBase(sample_df, "table-with-dash")

    def test_system_prompt_property(self, sample_df):
        qc = QueryChatBase(sample_df, "test_table")
        prompt = qc.system_prompt
        assert isinstance(prompt, str)
        assert "test_table" in prompt

    def test_client_method_returns_chat(self, sample_df):
        qc = QueryChatBase(sample_df, "test_table")
        client = qc.client()
        assert isinstance(client, chatlas.Chat)

    def test_client_with_tools_none(self, sample_df):
        qc = QueryChatBase(sample_df, "test_table")
        client = qc.client(tools=None)
        assert isinstance(client, chatlas.Chat)
        assert client.get_tools() == []

    def test_client_with_callbacks(self, sample_df):
        qc = QueryChatBase(sample_df, "test_table")
        update_called = []
        reset_called = []

        def update_dashboard(data):
            update_called.append(data)

        def reset_dashboard():
            reset_called.append(True)

        client = qc.client(
            update_dashboard=update_dashboard,
            reset_dashboard=reset_dashboard,
        )
        assert isinstance(client, chatlas.Chat)

    def test_public_client_does_not_register_handoff_tool(self, sample_df):
        qc = QueryChatBase(sample_df, "test_table")

        for client in (qc.client(tools="query"), qc.client(tools=None)):
            names = [tool.name for tool in client.get_tools()]
            assert all("handoff" not in name for name in names)

    def test_session_client_advertises_handoff_without_registering_tool(
        self, sample_df
    ):
        qc = QueryChatBase(sample_df, "test_table")

        client = qc._create_session_client(
            qc._table_set,
            tools=None,
            handoff_available=True,
        )

        assert "/handoff" in client.system_prompt
        assert client.get_tools() == []

    def test_cleanup(self, sample_df):
        qc = QueryChatBase(sample_df, "test_table")
        qc.cleanup()


class TestDataDict:
    def test_data_dict_path_accepted(self, tmp_path: Path) -> None:
        f = tmp_path / "spec.yaml"
        f.write_text('version: "0.1.0"\ntables:\n  t:\n    columns: []\n')
        df = pl.DataFrame({"x": [1]})
        qc = QueryChat(df, table_name="t", data_dict=str(f))
        assert len(qc._data_dicts) == 1
        assert "t" in qc._data_dicts[0].tables

    def test_data_dict_instance_accepted(self) -> None:
        dd = DataDict(tables={"t": TableSpec(columns=[])})
        df = pl.DataFrame({"x": [1]})
        qc = QueryChat(df, table_name="t", data_dict=dd)
        assert qc._data_dicts[0] is dd

    def test_data_dict_table_not_in_dict_is_allowed(self) -> None:
        dd = DataDict(tables={"other": TableSpec(columns=[])})
        df = pl.DataFrame({"x": [1]})
        qc = QueryChat(df, table_name="t", data_dict=dd)
        assert "t" in qc._data_sources

    def test_add_table_not_in_data_dict_is_allowed(self) -> None:
        dd = DataDict(
            tables={"t1": TableSpec(columns=[])},
        )
        df = pl.DataFrame({"x": [1]})
        qc = QueryChat(df, table_name="t1", data_dict=dd)
        df2 = pl.DataFrame({"y": [2]})
        qc.add_table(df2, "t2")
        assert "t2" in qc._data_sources

    def test_data_description_accepted(self) -> None:
        df = pl.DataFrame({"x": [1]})
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            QueryChat(df, table_name="t", data_description="some desc")
        assert not any(
            issubclass(warning.category, DeprecationWarning) for warning in w
        )


@pytest.fixture
def multi_table_engine():
    engine = create_engine("sqlite:///:memory:")
    with engine.connect() as conn:
        conn.execute(text("CREATE TABLE orders (id INTEGER PRIMARY KEY, amount REAL)"))
        conn.execute(text("CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT)"))
        conn.execute(text("INSERT INTO orders VALUES (1, 99.99), (2, 49.50)"))
        conn.execute(text("INSERT INTO customers VALUES (1, 'Alice'), (2, 'Bob')"))
        conn.commit()
    return engine


class TestAddTables:
    def test_auto_discovery_registers_all_tables(self, multi_table_engine):
        qc = QueryChatBase()
        with warnings.catch_warnings(record=True):
            warnings.simplefilter("always")
            qc.add_tables(multi_table_engine)
        assert set(qc.table_names()) == {"orders", "customers"}

    def test_explicit_tables_registers_only_those(self, multi_table_engine):
        qc = QueryChatBase()
        qc.add_tables(multi_table_engine, ["orders"])
        assert qc.table_names() == ["orders"]

    def test_nonexistent_table_raises(self, multi_table_engine):
        qc = QueryChatBase()
        with pytest.raises(ValueError, match="'nonexistent' not found"):
            qc.add_tables(multi_table_engine, ["nonexistent"])

    def test_duplicate_without_replace_raises(self, multi_table_engine):
        qc = QueryChatBase()
        qc.add_tables(multi_table_engine, ["orders"])
        with pytest.raises(ValueError, match="Table 'orders' already exists"):
            qc.add_tables(multi_table_engine, ["orders"])

    def test_replace_true_succeeds(self, multi_table_engine):
        qc = QueryChatBase()
        qc.add_tables(multi_table_engine, ["orders"])
        qc.add_tables(multi_table_engine, ["orders"], replace=True)
        assert "orders" in qc.table_names()

    def test_replace_preserves_table_order(self, multi_table_engine):
        """Replacing a non-last table keeps its original registration order."""
        qc = QueryChatBase()
        qc.add_tables(multi_table_engine, ["orders", "customers"])
        qc.add_tables(multi_table_engine, ["orders"], replace=True)
        assert qc.table_names() == ["orders", "customers"]

    def test_non_engine_raises_type_error(self, sample_df):
        qc = QueryChatBase()
        with pytest.raises(TypeError, match=r"sqlalchemy\.Engine or ibis SQLBackend"):
            qc.add_tables(sample_df)  # type: ignore[arg-type]

    def test_empty_list_raises(self, multi_table_engine):
        qc = QueryChatBase()
        with pytest.raises(ValueError, match="No tables found"):
            qc.add_tables(multi_table_engine, [])

    def test_system_prompt_built_exactly_once(self, multi_table_engine):
        qc = QueryChatBase()
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            qc.add_tables(multi_table_engine)
        multi_table_warns = [
            x
            for x in w
            if issubclass(x.category, UserWarning)
            and "Multiple tables" in str(x.message)
        ]
        assert len(multi_table_warns) == 1


@pytest.fixture
def ibis_backend_with_tables():
    """Ibis DuckDB backend with orders/customers tables."""
    ibis = pytest.importorskip("ibis", reason="ibis not installed")
    conn = ibis.duckdb.connect()
    conn.create_table(
        "orders",
        {"id": [1, 2], "amount": [100.0, 200.0]},
    )
    conn.create_table(
        "customers",
        {"id": [1, 2], "name": ["Alice", "Bob"]},
    )
    yield conn
    conn.disconnect()


class TestAddTablesIbis:
    @xfail_ibis_duckdb2
    def test_auto_discovery_registers_all_tables(self, ibis_backend_with_tables):
        qc = QueryChatBase()
        with warnings.catch_warnings(record=True):
            warnings.simplefilter("always")
            qc.add_tables(ibis_backend_with_tables)
        assert set(qc.table_names()) == {"orders", "customers"}

    def test_explicit_tables_registers_only_those(self, ibis_backend_with_tables):
        qc = QueryChatBase()
        qc.add_tables(ibis_backend_with_tables, ["orders"])
        assert qc.table_names() == ["orders"]

    def test_nonexistent_table_raises(self, ibis_backend_with_tables):
        from ibis.common.exceptions import TableNotFound

        qc = QueryChatBase()
        with pytest.raises(TableNotFound):
            qc.add_tables(ibis_backend_with_tables, ["nonexistent"])

    def test_duplicate_without_replace_raises(self, ibis_backend_with_tables):
        qc = QueryChatBase()
        qc.add_tables(ibis_backend_with_tables, ["orders"])
        with pytest.raises(ValueError, match="Table 'orders' already exists"):
            qc.add_tables(ibis_backend_with_tables, ["orders"])

    def test_replace_true_succeeds(self, ibis_backend_with_tables):
        qc = QueryChatBase()
        qc.add_tables(ibis_backend_with_tables, ["orders"])
        qc.add_tables(ibis_backend_with_tables, ["orders"], replace=True)
        assert "orders" in qc.table_names()

    def test_registered_sources_are_ibis(self, ibis_backend_with_tables):
        from querychat._datasource import IbisSource

        qc = QueryChatBase()
        qc.add_tables(ibis_backend_with_tables, ["orders"])
        assert isinstance(qc._data_sources["orders"], IbisSource)

    @xfail_ibis_duckdb2
    def test_system_prompt_built_exactly_once(self, ibis_backend_with_tables):
        qc = QueryChatBase()
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            qc.add_tables(ibis_backend_with_tables)
        multi_table_warns = [
            x
            for x in w
            if issubclass(x.category, UserWarning)
            and "Multiple tables" in str(x.message)
        ]
        assert len(multi_table_warns) == 1


def test_add_table_rejects_data_source_name_mismatch(sample_df):
    """Reject registering a DataSource under a name its connection doesn't have."""
    qc = QueryChatBase()
    mismatched = DataFrameSource(sample_df, "orders")

    with pytest.raises(ValueError, match="does not match"):
        qc.add_table(mismatched, "users")
    mismatched.cleanup()
    assert qc.table_names() == []


def test_history_stored_verbatim_no_default_substitution():
    """
    QueryChatBase stores history exactly as given -- including None -- so callers
    can later distinguish 'never set' from 'explicitly set to a falsy/true value'.
    """
    df = pd.DataFrame({"a": [1, 2, 3]})

    qc_default = QueryChatBase(df, "a_table")
    assert qc_default.history is None

    qc_explicit_false = QueryChatBase(df, "a_table2", history=False)
    assert qc_explicit_false.history is False

    qc_explicit_true = QueryChatBase(df, "a_table3", history=True)
    assert qc_explicit_true.history is True


class TestLateConfigurationChanges:
    def test_add_new_table_after_sessions_started_warns(self, sample_df):
        qc = QueryChatBase(sample_df, "users")
        qc._sessions_started = True

        with pytest.warns(UserWarning, match="after a session has started"):
            qc.add_table(sample_df, "other")

        assert qc.table_names() == ["users", "other"]

    def test_add_new_table_after_sessions_started_parks_old_set(self, sample_df):
        qc = QueryChatBase(sample_df, "users")
        old_set = qc._table_set
        old_set.executor  # noqa: B018 (forces the cached executor to build)
        qc._sessions_started = True

        with (  # noqa: PT031 (asserts before/after cleanup() inside the same warns block)
            pytest.warns(UserWarning, match="after a session has started"),
            patch.object(old_set, "cleanup_executor") as cleanup_executor,
        ):
            qc.add_table(sample_df, "other")
            cleanup_executor.assert_not_called()
            assert qc._superseded_table_sets == [old_set]

            qc.cleanup()
            cleanup_executor.assert_called_once()
        assert qc._superseded_table_sets == []

    def test_replace_after_sessions_started_raises(self, sample_df):
        qc = QueryChatBase(sample_df, "users")
        qc._sessions_started = True

        with pytest.raises(RuntimeError, match="replace or remove"):
            qc.add_table(sample_df, "users", replace=True)
        assert qc._superseded_table_sets == []

    def test_failed_add_table_after_sessions_started_does_not_warn(
        self, sample_df, multi_table_engine
    ):
        qc = QueryChatBase(sample_df, "users")
        qc._sessions_started = True

        # Mixing a SQLAlchemy source with the existing DataFrame source fails
        # validation; a change that never took effect must not warn about it.
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            with pytest.raises(ValueError, match="same type"):
                qc.add_table(multi_table_engine, "orders")
        assert not any("after a session has started" in str(x.message) for x in w)
        assert qc.table_names() == ["users"]

    def test_rejected_replace_after_sessions_started_leaves_set_untouched(
        self, sample_df
    ):
        qc = QueryChatBase(sample_df, "users")
        old_set = qc._table_set
        qc._sessions_started = True

        with pytest.raises(RuntimeError, match="replace or remove"):
            qc.add_table(sample_df, "users", replace=True)
        assert qc._table_set is old_set

    def test_failed_add_tables_after_sessions_started_does_not_warn(
        self, sample_df, multi_table_engine
    ):
        qc = QueryChatBase(sample_df, "users")
        qc._sessions_started = True

        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            with pytest.raises(ValueError, match="same type"):
                qc.add_tables(multi_table_engine)
        assert not any("after a session has started" in str(x.message) for x in w)
        assert qc.table_names() == ["users"]

    def test_remove_after_sessions_started_raises(self, sample_df):
        qc = QueryChatBase(sample_df, "users")
        qc.add_table(sample_df, "other")
        qc._sessions_started = True

        with pytest.raises(RuntimeError, match="replace or remove"):
            qc.remove_table("other")
        assert qc.table_names() == ["users", "other"]

    def test_add_tables_replace_after_sessions_started_raises(
        self, multi_table_engine
    ):
        qc = QueryChatBase()
        qc.add_tables(multi_table_engine)
        qc._sessions_started = True

        with pytest.raises(RuntimeError, match="replace or remove"):
            qc.add_tables(multi_table_engine, replace=True)

    def test_before_sessions_start_replace_closes_old_source_immediately(
        self, sample_df
    ):
        qc = QueryChatBase(sample_df, "users")
        old_source = qc._data_sources["users"]

        with patch.object(old_source, "cleanup") as cleanup:
            qc.add_table(sample_df, "users", replace=True)
            cleanup.assert_called_once()

    def test_data_sources_accessor_is_read_only(self, sample_df):
        qc = QueryChatBase(sample_df, "users")
        with pytest.raises(TypeError):
            qc._data_sources["x"] = object()  # type: ignore[index]

    def test_data_sources_accessor_is_empty_when_deferred(self):
        assert dict(QueryChatBase(None, "users")._data_sources) == {}
