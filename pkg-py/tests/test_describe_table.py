"""Tests for describing a table from its data dictionary and live schema."""

import narwhals.stable.v1 as nw
import polars as pl
import pytest
from querychat import QueryChat
from querychat._data_dict import (
    ColumnSpec,
    DataDict,
    RelationshipSpec,
    TableSpec,
    describe_table,
)
from querychat._datasource import DataFrameSource
from querychat._query_executor import DataSourceExecutor


@pytest.fixture
def executor():
    df = pl.DataFrame({"amount": [10, 20], "status": ["a", "b"], "ssn": ["x1", "y2"]})
    return DataSourceExecutor({"orders": DataFrameSource(nw.from_native(df), "orders")})


def describe(executor, *columns: ColumnSpec, **table):
    dd = DataDict(tables=[TableSpec(name="orders", columns=list(columns), **table)])
    return describe_table("orders", [dd], executor, categorical_threshold=10)


def test_without_a_dictionary(executor):
    result = describe_table("orders", [], executor, categorical_threshold=10)
    assert result.text.startswith("Table: orders\nColumns:\n- amount (INTEGER)")
    assert "Range: 10 to 20" in result.text


def test_partly_documented_columns_keep_their_live_stats(executor):
    result = describe(
        executor,
        ColumnSpec(name="amount", description="Order total."),
        ColumnSpec(name="status", label="Status"),
    )
    columns = {c.name: c for c in result.columns}
    assert (columns["amount"].min_val, columns["amount"].max_val) == (10, 20)
    assert columns["amount"].description == "Order total."
    assert columns["status"].categories == ["a", "b"]


def test_documented_values_and_ranges_replace_live_stats(executor):
    result = describe(
        executor,
        ColumnSpec(name="amount", values={"10": "Low", "20": "High"}),
        ColumnSpec(name="status", values=["a", "b", "c"]),
    )
    columns = {c.name: c for c in result.columns}
    assert columns["amount"].min_val is None
    assert columns["amount"].categories == ["10", "20"]
    assert columns["status"].categories == ["a", "b", "c"]


def test_restricted_columns_get_no_live_stats(executor):
    result = describe(executor, ColumnSpec(name="ssn", display="restricted"))
    assert "ssn" in result.text
    assert "x1" not in result.text


def test_includes_table_and_column_prose(executor):
    result = describe(
        executor,
        ColumnSpec(name="amount", details="Excludes tax.\nRefunds are negative."),
        description="One row per order.",
        details="Test orders have status 'a'.",
    )
    assert result.text.startswith(
        "Table: orders\n"
        "Description: One row per order.\n"
        "Details: Test orders have status 'a'.\n"
        "Columns:"
    )
    assert "  Details: Excludes tax. Refunds are negative." in result.text


def test_names_documented_columns_missing_from_the_table(executor):
    result = describe(executor, ColumnSpec(name="amount"), ColumnSpec(name="discount"))
    assert (
        "Documented in the data dictionary but not present in the table: discount."
        in result.text
    )


def test_matches_columns_ignoring_case(executor):
    result = describe(executor, ColumnSpec(name="SSN", display="restricted"))
    assert "x1" not in result.text
    assert "not present" not in result.text


def test_prefers_an_exact_column_match():
    spec = TableSpec(name="t", columns=[ColumnSpec(name="ID"), ColumnSpec(name="id")])
    assert spec.get_column("id") is spec.columns[1]
    assert spec.get_column("Id") is spec.columns[0]


def test_shows_the_documented_range_of_a_text_column(executor):
    result = describe(
        executor,
        ColumnSpec(name="status", range=["a", None], values=["a", "b"]),
    )
    assert "  Range: a to ?\n  Categorical values: 'a', 'b'" in result.text


def test_includes_only_relationships_involving_the_table(executor):
    dd = DataDict(
        tables=[TableSpec(name="orders")],
        relationships=[
            RelationshipSpec(
                join="orders.customer_id = customers.id",
                cardinality="many-to-one",
                description="Who placed the order.",
                conflicts=["name"],
            ),
            RelationshipSpec(
                join="parent.id = child.parent_id",
                aliases={"parent": "orders", "child": "orders"},
            ),
            RelationshipSpec(join="reorders.id = customers.id"),
        ],
    )
    text = describe_table("orders", [dd], executor, categorical_threshold=10).text
    assert (
        "Relationships:\n"
        "- orders.customer_id = customers.id (many-to-one): Who placed the order. "
        "Same name, different meaning: name.\n"
        "- parent.id = child.parent_id: Aliases: parent=orders, child=orders."
    ) in text
    assert "reorders" not in text


def test_dictionary_details_are_part_of_the_prompt():
    assert DataDict(details="Fiscal years start in July.").to_prompt_dict() == {
        "details": "Fiscal years start in July."
    }


def test_handoff_gets_the_whole_dictionary():
    qc = QueryChat(
        pl.DataFrame({"arr": [10, 20]}),
        "orders",
        data_dict=DataDict(
            description="EU region only.",
            details="Fiscal years start in July.",
            tables=[TableSpec(name="orders", columns=[ColumnSpec(name="arr")])],
            glossary={"ARR": "Annual recurring revenue"},
        ),
    )
    qc.add_table(pl.DataFrame({"id": [1]}), "customers")
    text = qc._describe_data(qc._require_table_set("test"))
    assert "EU region only." in text
    assert "Fiscal years start in July." in text
    assert "Annual recurring revenue" in text
    assert "Table: orders" in text
    assert "Table: customers" in text
