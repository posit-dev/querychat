"""Tests for describing a table from its data dictionary and live schema."""

import narwhals.stable.v1 as nw
import polars as pl
import pytest
from querychat._data_dict import (
    DEFINITIONS_HEADING,
    ColumnSpec,
    DataDict,
    DefinitionSpec,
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


def test_includes_definitions(executor):
    result = describe(
        executor,
        definitions=[
            DefinitionSpec(
                name="realized",
                label="Realized",
                description="Orders that shipped.",
                details="Excludes tests.\nSee the wiki.",
                expr="status = 'a'",
            ),
            DefinitionSpec(
                name="net_revenue",
                expr="sum(amount[realized])\n",
                language="r",
            ),
        ],
    )
    assert result.text.endswith(
        f"\n\n{DEFINITIONS_HEADING}\n"
        "- realized: status = 'a'\n"
        "  Label: Realized\n"
        "  Description: Orders that shipped.\n"
        "  Details: Excludes tests. See the wiki.\n"
        "- net_revenue (written in r): sum(amount[realized])"
    )


def test_omits_the_definitions_section_without_definitions(executor):
    assert "Definitions" not in describe(executor).text


def test_reads_definitions_from_yaml(executor, tmp_path):
    path = tmp_path / "sales.yaml"
    path.write_text(
        "tables:\n"
        "  - name: orders\n"
        "    definitions:\n"
        "      - name: total\n"
        "        expr: SUM(amount)\n"
        "        todo: Confirm with finance.\n"
    )
    dd = DataDict.from_yaml(path)
    text = describe_table("orders", [dd], executor, categorical_threshold=10).text
    assert "- total: SUM(amount)" in text


def test_dictionary_details_are_part_of_the_prompt():
    assert DataDict(details="Fiscal years start in July.").to_prompt_dict() == {
        "details": "Fiscal years start in July."
    }
