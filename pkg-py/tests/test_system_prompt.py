"""Unit tests for QueryChatSystemPrompt class."""

import tempfile
from pathlib import Path

import narwhals.stable.v1 as nw
import pandas as pd
import polars as pl
import pytest
import querychat
from querychat._data_dict import DataDict, RelationshipSpec, TableSpec
from querychat._datasource import DataFrameSource
from querychat._system_prompt import QueryChatSystemPrompt


@pytest.fixture
def sample_data_source():
    """Create a sample DataFrameSource for testing."""
    df = nw.from_native(
        pd.DataFrame(
            {
                "id": [1, 2, 3],
                "name": ["Alice", "Bob", "Charlie"],
                "age": [25, 30, 35],
            }
        )
    )
    return DataFrameSource(df, "test_table")


@pytest.fixture
def sample_prompt_template():
    """Create a sample prompt template for testing."""
    return """Database Type: {{db_type}}
Tables: {{{tables_overview}}}
{{#data_description}}Data: {{data_description}}{{/data_description}}
{{#extra_instructions}}Instructions: {{extra_instructions}}{{/extra_instructions}}
{{#has_tool_update}}UPDATE TOOL ENABLED{{/has_tool_update}}
{{#has_tool_query}}QUERY TOOL ENABLED{{/has_tool_query}}
{{#include_query_guidelines}}QUERY GUIDELINES{{/include_query_guidelines}}
"""


def _make_system_prompt(
    data_sources: dict,
    data_dicts: list[DataDict] | None = None,
    **kwargs,
) -> QueryChatSystemPrompt:
    return QueryChatSystemPrompt(
        prompt_template=None,
        data_sources=data_sources,
        data_dicts=data_dicts or [],
        **kwargs,
    )


def test_system_prompt_contains_table_names(sample_data_source) -> None:
    sp = _make_system_prompt({"mytable": sample_data_source})
    rendered = sp.render({"query"})
    assert "mytable" in rendered


def test_system_prompt_no_schema_block(sample_data_source) -> None:
    sp = _make_system_prompt({"mytable": sample_data_source})
    rendered = sp.render({"query"})
    # Schema block should be gone — no "Columns:" section in prompt
    assert "Columns:" not in rendered


def test_system_prompt_includes_table_description() -> None:
    df = nw.from_native(pl.DataFrame({"x": [1]}))
    source = DataFrameSource(df, "orders")
    dd = DataDict(
        tables=[TableSpec(name="orders", description="Order records.")],
    )
    sp = _make_system_prompt({"orders": source}, data_dicts=[dd])
    rendered = sp.render({"query"})
    assert "Order records." in rendered


def test_system_prompt_includes_glossary() -> None:
    df = nw.from_native(pl.DataFrame({"x": [1]}))
    source = DataFrameSource(df, "orders")
    dd = DataDict(
        tables=[TableSpec(name="orders")],
        glossary={"churn": "No orders in 90 days."},
    )
    sp = _make_system_prompt({"orders": source}, data_dicts=[dd])
    rendered = sp.render({"query"})
    assert "churn" in rendered
    assert "No orders in 90 days." in rendered


def test_system_prompt_includes_relationships() -> None:
    df = nw.from_native(pl.DataFrame({"x": [1]}))
    source = DataFrameSource(df, "orders")
    dd = DataDict(
        tables=[TableSpec(name="orders")],
        relationships=[
            RelationshipSpec(
                join="orders.customer_id = customers.id",
                cardinality="many-to-one",
                description="Order placed by customer.",
            )
        ],
    )
    sp = _make_system_prompt({"orders": source}, data_dicts=[dd])
    rendered = sp.render({"query"})
    assert "orders.customer_id = customers.id" in rendered


def test_system_prompt_no_glossary_section_when_empty(sample_data_source) -> None:
    sp = _make_system_prompt({"t": sample_data_source})
    rendered = sp.render({"query"})
    assert "<glossary>" not in rendered


class TestQueryChatSystemPromptInit:
    """Tests for QueryChatSystemPrompt initialization."""

    def test_init_with_string_template(
        self, sample_data_source, sample_prompt_template
    ):
        """Test initialization with string template."""
        prompt = QueryChatSystemPrompt(
            prompt_template=sample_prompt_template,
            data_source=sample_data_source,
        )

        assert prompt.template == sample_prompt_template
        assert prompt.data_source == sample_data_source
        assert prompt.data_description is None
        assert prompt.extra_instructions is None
        assert prompt.categorical_threshold == 20

    def test_init_with_path_template(self, sample_data_source):
        """Test initialization with Path template."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False) as f:
            f.write("Template from file: {{db_type}}")
            template_path = Path(f.name)

        try:
            prompt = QueryChatSystemPrompt(
                prompt_template=template_path,
                data_source=sample_data_source,
            )

            assert prompt.template == "Template from file: {{db_type}}"
        finally:
            template_path.unlink()

    def test_init_with_string_data_description(
        self, sample_data_source, sample_prompt_template
    ):
        """Test initialization with string data description."""
        prompt = QueryChatSystemPrompt(
            prompt_template=sample_prompt_template,
            data_source=sample_data_source,
            data_description="This is test data",
        )

        assert prompt.data_description == "This is test data"

    def test_init_with_path_data_description(
        self, sample_data_source, sample_prompt_template
    ):
        """Test initialization with Path data description."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
            f.write("Data description from file")
            desc_path = Path(f.name)

        try:
            prompt = QueryChatSystemPrompt(
                prompt_template=sample_prompt_template,
                data_source=sample_data_source,
                data_description=desc_path,
            )

            assert prompt.data_description == "Data description from file"
        finally:
            desc_path.unlink()

    def test_init_with_string_extra_instructions(
        self, sample_data_source, sample_prompt_template
    ):
        """Test initialization with string extra instructions."""
        prompt = QueryChatSystemPrompt(
            prompt_template=sample_prompt_template,
            data_source=sample_data_source,
            extra_instructions="Be concise",
        )

        assert prompt.extra_instructions == "Be concise"

    def test_init_with_path_extra_instructions(
        self, sample_data_source, sample_prompt_template
    ):
        """Test initialization with Path extra instructions."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
            f.write("Instructions from file")
            instr_path = Path(f.name)

        try:
            prompt = QueryChatSystemPrompt(
                prompt_template=sample_prompt_template,
                data_source=sample_data_source,
                extra_instructions=instr_path,
            )

            assert prompt.extra_instructions == "Instructions from file"
        finally:
            instr_path.unlink()

    def test_init_with_custom_categorical_threshold(
        self, sample_data_source, sample_prompt_template
    ):
        """Test initialization with custom categorical threshold."""
        prompt = QueryChatSystemPrompt(
            prompt_template=sample_prompt_template,
            data_source=sample_data_source,
            categorical_threshold=15,
        )

        assert prompt.categorical_threshold == 15


class TestQueryChatSystemPromptRender:
    """Tests for QueryChatSystemPrompt.render() method."""

    def test_handoff_guidance_only_rendered_when_available(self, sample_data_source):
        prompt = QueryChatSystemPrompt(
            prompt_template=None,
            data_source=sample_data_source,
        )

        shiny_prompt = prompt.render(tools=None, handoff_available=True)
        public_prompt = prompt.render(tools=None)

        assert "/handoff" in shiny_prompt
        assert "save, share, export, package, reproduce, or continue" in shiny_prompt
        assert "/handoff" not in public_prompt

    def test_render_with_both_tools(self, sample_data_source, sample_prompt_template):
        """Test rendering with both tools enabled."""
        prompt = QueryChatSystemPrompt(
            prompt_template=sample_prompt_template,
            data_source=sample_data_source,
        )

        rendered = prompt.render(tools=("update", "query"))

        assert "UPDATE TOOL ENABLED" in rendered
        assert "QUERY TOOL ENABLED" in rendered
        assert "QUERY GUIDELINES" in rendered
        assert "Database Type:" in rendered
        assert "Tables:" in rendered

    def test_render_with_query_only(self, sample_data_source, sample_prompt_template):
        """Test rendering with only query tool enabled."""
        prompt = QueryChatSystemPrompt(
            prompt_template=sample_prompt_template,
            data_source=sample_data_source,
        )

        rendered = prompt.render(tools=("query",))

        assert "UPDATE TOOL ENABLED" not in rendered
        assert "QUERY TOOL ENABLED" in rendered
        assert "QUERY GUIDELINES" in rendered

    def test_render_with_update_only(self, sample_data_source, sample_prompt_template):
        """Test rendering with only update tool enabled."""
        prompt = QueryChatSystemPrompt(
            prompt_template=sample_prompt_template,
            data_source=sample_data_source,
        )

        rendered = prompt.render(tools=("update",))

        assert "UPDATE TOOL ENABLED" in rendered
        assert "QUERY TOOL ENABLED" not in rendered
        assert "QUERY GUIDELINES" in rendered

    def test_render_with_no_tools(self, sample_data_source, sample_prompt_template):
        """Test rendering with no tools enabled."""
        prompt = QueryChatSystemPrompt(
            prompt_template=sample_prompt_template,
            data_source=sample_data_source,
        )

        rendered = prompt.render(tools=None)

        assert "UPDATE TOOL ENABLED" not in rendered
        assert "QUERY TOOL ENABLED" not in rendered
        assert "QUERY GUIDELINES" not in rendered

    def test_render_includes_data_description(
        self, sample_data_source, sample_prompt_template
    ):
        """Test that rendering includes data description when provided."""
        prompt = QueryChatSystemPrompt(
            prompt_template=sample_prompt_template,
            data_source=sample_data_source,
            data_description="Test data description",
        )

        rendered = prompt.render(tools=("query",))

        assert "Data: Test data description" in rendered

    def test_render_includes_extra_instructions(
        self, sample_data_source, sample_prompt_template
    ):
        """Test that rendering includes extra instructions when provided."""
        prompt = QueryChatSystemPrompt(
            prompt_template=sample_prompt_template,
            data_source=sample_data_source,
            extra_instructions="Be very concise",
        )

        rendered = prompt.render(tools=("query",))

        assert "Instructions: Be very concise" in rendered

    def test_render_includes_table_name(
        self, sample_data_source, sample_prompt_template
    ):
        """Test that rendering includes the table name in the overview."""
        prompt = QueryChatSystemPrompt(
            prompt_template=sample_prompt_template,
            data_source=sample_data_source,
        )

        rendered = prompt.render(tools=("query",))

        assert "Tables:" in rendered
        assert "test_table" in rendered

    def test_render_includes_db_type(self, sample_data_source, sample_prompt_template):
        """Test that rendering includes database type."""
        prompt = QueryChatSystemPrompt(
            prompt_template=sample_prompt_template,
            data_source=sample_data_source,
        )

        rendered = prompt.render(tools=("query",))

        assert "Database Type:" in rendered
        assert sample_data_source.get_db_type() in rendered


class TestVizPromptConditionals:
    """Tests for visualization-related conditional rendering in the real prompt."""

    def test_graceful_recovery_fallback_excluded_without_query_tool(
        self, sample_data_source
    ):
        """
        When only visualize is enabled (no query tool), the fallback
        to querychat_query should not appear in the rendered prompt.
        """
        template_path = (
            Path(__file__).parent.parent / "src" / "querychat" / "prompts" / "prompt.md"
        )
        prompt = QueryChatSystemPrompt(
            prompt_template=template_path,
            data_source=sample_data_source,
        )

        rendered = prompt.render(tools=("update", "visualize"))

        assert "fall back to" not in rendered

    def test_collapsed_guidance_included_with_both_tools(self, sample_data_source):
        """
        When both query and visualize are enabled, the collapsed query
        guidance should appear in the system prompt.
        """
        template_path = (
            Path(__file__).parent.parent / "src" / "querychat" / "prompts" / "prompt.md"
        )
        prompt = QueryChatSystemPrompt(
            prompt_template=template_path,
            data_source=sample_data_source,
        )

        rendered = prompt.render(tools=("update", "query", "visualize"))

        assert "Avoid redundant expanded results" in rendered

    def test_viz_only_has_no_cannot_query_message(self, sample_data_source):
        """
        When only visualize is enabled (no query tool), the rendered prompt
        should NOT contain "cannot query or analyze" and SHOULD contain
        "Visualizing Data".
        """
        template_path = (
            Path(__file__).parent.parent / "src" / "querychat" / "prompts" / "prompt.md"
        )
        prompt = QueryChatSystemPrompt(
            prompt_template=template_path,
            data_source=sample_data_source,
        )

        rendered = prompt.render(tools=("visualize",))

        assert "cannot query or analyze" not in rendered
        assert "Visualizing Data" in rendered

    def test_collapsed_guidance_only_with_both_tools(self, sample_data_source):
        """
        The "Avoid redundant expanded results" guidance should only appear
        when both query and visualize are enabled.
        """
        template_path = (
            Path(__file__).parent.parent / "src" / "querychat" / "prompts" / "prompt.md"
        )
        prompt = QueryChatSystemPrompt(
            prompt_template=template_path,
            data_source=sample_data_source,
        )

        rendered_both = prompt.render(tools=("query", "visualize"))
        rendered_query_only = prompt.render(tools=("query",))
        rendered_viz_only = prompt.render(tools=("visualize",))

        assert "Avoid redundant expanded results" in rendered_both
        assert "Avoid redundant expanded results" not in rendered_query_only
        assert "Avoid redundant expanded results" not in rendered_viz_only


class TestDataDictYamlRendering:
    """Tests for YAML-based data dict rendering in the system prompt."""

    def _make_source(self, table_name: str) -> DataFrameSource:
        df = nw.from_native(pl.DataFrame({"x": [1]}))
        return DataFrameSource(df, table_name)

    def test_no_dict_renders_flat_tables_block(self) -> None:
        sp = _make_system_prompt({"mytable": self._make_source("mytable")})
        rendered = sp.render({"query"})
        assert "<tables>" in rendered
        assert "<data-dict" not in rendered

    def test_single_dict_renders_xml_tag_with_name(self) -> None:
        dd = DataDict(
            name="sales", tables=[TableSpec(name="orders", description="Orders.")]
        )
        sp = _make_system_prompt(
            {"orders": self._make_source("orders")}, data_dicts=[dd]
        )
        rendered = sp.render({"query"})
        assert '<data-dict name="sales">' in rendered
        assert "Orders." in rendered

    def test_xml_tag_includes_description_attribute(self) -> None:
        dd = DataDict(name="sales", description="Sales domain data", tables=[])
        sp = _make_system_prompt(
            {"orders": self._make_source("orders")}, data_dicts=[dd]
        )
        rendered = sp.render({"query"})
        assert 'description="Sales domain data"' in rendered

    def test_xml_tag_omits_description_when_absent(self) -> None:
        dd = DataDict(name="sales", tables=[])
        sp = _make_system_prompt(
            {"orders": self._make_source("orders")}, data_dicts=[dd]
        )
        rendered = sp.render({"query"})
        assert "description=" not in rendered

    def test_yaml_body_excludes_name_and_description(self) -> None:
        dd = DataDict(name="sales", description="Sales domain data", tables=[])
        sp = _make_system_prompt(
            {"orders": self._make_source("orders")}, data_dicts=[dd]
        )
        rendered = sp.render({"query"})
        # name and description belong in the XML tag, not the YAML body
        assert "name: sales" not in rendered
        assert "description: Sales domain data" not in rendered

    def test_yaml_body_includes_tables_relationships_glossary(self) -> None:
        dd = DataDict(
            name="sales",
            tables=[TableSpec(name="orders", description="Order records.")],
            relationships=[RelationshipSpec(join="orders.customer_id = customers.id")],
            glossary={"churn": "No orders in 90 days."},
        )
        sp = _make_system_prompt(
            {"orders": self._make_source("orders")}, data_dicts=[dd]
        )
        rendered = sp.render({"query"})
        assert "orders.customer_id = customers.id" in rendered
        assert "churn" in rendered
        assert "Order records." in rendered

    def test_multiple_dicts_render_sibling_xml_tags(self) -> None:
        dd1 = DataDict(
            name="sales", tables=[TableSpec(name="orders", description="Orders")]
        )
        dd2 = DataDict(
            name="catalog", tables=[TableSpec(name="products", description="Products")]
        )
        sp = _make_system_prompt(
            {
                "orders": self._make_source("orders"),
                "products": self._make_source("products"),
            },
            data_dicts=[dd1, dd2],
        )
        rendered = sp.render({"query"})
        assert '<data-dict name="sales">' in rendered
        assert '<data-dict name="catalog">' in rendered
        assert rendered.count("<data-dict") == 2

    def test_multi_table_no_dict_emits_warning(self) -> None:
        with pytest.warns(UserWarning, match="data_dict"):
            _make_system_prompt(
                {
                    "orders": self._make_source("orders"),
                    "products": self._make_source("products"),
                }
            )


@pytest.mark.parametrize(
    ("tools", "present", "absent"),
    [
        ({"update", "query"}, "querychat_query", "querychat_lookup_values"),
        ({"update"}, "querychat_lookup_values", None),
        ({"visualize"}, "querychat_lookup_values", None),
        (None, None, "to find the exact value"),
    ],
)
def test_packaged_prompt_names_the_available_lookup_tool(
    sample_data_source, tools, present, absent
) -> None:
    template = Path(querychat.__file__).parent / "prompts" / "prompt.md"
    rendered = QueryChatSystemPrompt(
        prompt_template=template,
        data_sources={"test_table": sample_data_source},
    ).render(tools)

    if present is not None:
        assert f"call `{present}` to find the exact value" in rendered
    if absent is not None:
        assert absent not in rendered
