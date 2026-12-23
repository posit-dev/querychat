"""Tests for visualization tool functions."""

import importlib.metadata
import importlib.util
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import ggsql
import narwhals.stable.v1 as nw
import polars as pl
import pytest
import vl_convert
from querychat._datasource import DataFrameSource, SQLAlchemySource
from querychat._query_executor import DataSourceExecutor, DuckDBExecutor
from querychat._system_prompt import QueryChatSystemPrompt
from querychat._utils import read_prompt_template
from querychat._viz_ggsql import ExecutorReader
from querychat.tools import tool_visualize
from querychat.types import VisualizeData, VisualizeResult
from sqlalchemy import create_engine

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "src" / "querychat" / "prompts"


class TestVizDependencyCheck:
    def test_missing_ggsql_warns_and_drops_viz(self, monkeypatch):
        """Requesting viz tools without ggsql warns and drops the tool."""
        real_find_spec = importlib.util.find_spec

        def mock_find_spec(name, *args, **kwargs):
            if name == "ggsql":
                return None
            return real_find_spec(name, *args, **kwargs)

        monkeypatch.setattr(importlib.util, "find_spec", mock_find_spec)

        from querychat._querychat_base import normalize_tools

        with pytest.warns(UserWarning, match="pip install querychat\\[viz\\]"):
            resolved = normalize_tools(("visualize",), default=None)
        assert resolved == set()

    def test_outdated_ggsql_warns_and_drops_viz(self, monkeypatch):
        """The prompts teach 0.6.0 syntax, which older ggsql can't parse."""
        real_version = importlib.metadata.version
        monkeypatch.setattr(
            importlib.metadata,
            "version",
            lambda name: "0.5.2" if name == "ggsql" else real_version(name),
        )

        from querychat._querychat_base import normalize_tools

        with pytest.warns(UserWarning, match=r"ggsql>=0\.6\.0"):
            resolved = normalize_tools(("visualize",), default=None)
        assert resolved == set()

    def test_default_tools_include_visualize(self):
        """The default tool set should include the visualize tool."""
        from querychat._querychat_base import DEFAULT_TOOLS

        assert "visualize" in DEFAULT_TOOLS

    def test_no_error_without_viz_tools(self):
        """Non-viz tool configs should not check for ggsql."""
        from querychat._querychat_base import normalize_tools

        # Should not raise
        normalize_tools(("update", "query"), default=None)
        normalize_tools(None, default=None)

    def test_check_deps_false_skips_check(self, monkeypatch):
        """check_deps=False should skip the dependency check."""
        monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a, **kw: None)

        from querychat._querychat_base import normalize_tools

        # Should not raise even though find_spec returns None for everything
        result = normalize_tools(("visualize",), default=None, check_deps=False)
        assert result == {"visualize"}


def test_ggsql_syntax_reference_uses_range_not_errorbar():
    syntax = (PROMPTS_DIR / "ggsql-syntax.md").read_text()
    assert "`range`" in syntax
    assert "`errorbar`" not in syntax


def test_ggsql_syntax_reference_does_not_teach_one_ended_segment():
    syntax = (PROMPTS_DIR / "ggsql-syntax.md").read_text()
    assert "segment can omit one endpoint" not in syntax
    assert (
        "Requires `x`, `y`, `xend`, `yend`" in syntax
        or "Requires x, y, xend, yend" in syntax
    )


def test_ggsql_syntax_reference_does_not_teach_stale_column_casing_workaround():
    syntax = (PROMPTS_DIR / "ggsql-syntax.md").read_text()
    assert "Column casing in VISUALISE" not in syntax
    assert "ROOM_TYPE" not in syntax


def test_ggsql_syntax_reference_does_not_repeat_charts_vs_tables_note():
    syntax = (PROMPTS_DIR / "ggsql-syntax.md").read_text()
    assert "**Charts vs Tables**" not in syntax


def test_ggsql_syntax_reference_lists_only_real_geoms():
    syntax = (PROMPTS_DIR / "ggsql-syntax.md").read_text()
    table = syntax.split("**Geom types:**")[1].split("\n- ")[0]
    geoms = re.findall(r"`(\w+)`", table)
    assert "point" in geoms

    unknown = [
        geom
        for geom in geoms
        if any(
            re.search("Parse error|not recognized", error["message"])
            for error in ggsql.validate(
                f"SELECT 1 AS x VISUALISE x DRAW {geom}"
            ).errors()
        )
    ]
    assert unknown == []


def complete_examples():
    syntax = (PROMPTS_DIR / "ggsql-syntax.md").read_text()
    section = syntax.split("## Complete Examples")[1].split("## Important Notes")[0]
    examples = re.findall(r"\*\*(.+?):\*\*\n```sql\n(.*?)```", section, re.DOTALL)
    return [
        pytest.param(query, id=name, marks=ggsql_bug_marks(query))
        for name, query in examples
    ]


def ggsql_bug_marks(query: str) -> list[pytest.MarkDecorator]:
    if "PLACE" in query:
        reason = "ggsql.validate() rejects valid PLACE layers until a release has posit-dev/ggsql#634"
    elif "DRAW text" in query or "TO polar" in query:
        reason = "ggsql emits specs that Altair rejects (posit-dev/ggsql#660)"
    else:
        return []
    return [pytest.mark.xfail(reason=reason)]


@pytest.fixture
def example_executor():
    """Provide the tables that the syntax reference's examples query."""
    n = 60
    days = [date(2024, 1, 1) + timedelta(days=3 * i) for i in range(n)]
    hours = [datetime(2024, 1, 1) + timedelta(hours=i) for i in range(n)]  # noqa: DTZ001
    values = [float(i % 13) for i in range(n)]
    groups = ["ABC"[i % 3] for i in range(n)]
    tables = {
        "sales": {
            "date": days,
            "year": [d.year for d in days],
            "revenue": values,
            "region": groups,
        },
        "orders": {"order_date": days, "amount": values},
        "products": {"category": groups},
        "cars": {"mpg": values, "hp": values[::-1], "cylinders": values},
        "measurements": {"value": values, "category": groups},
        "weather": {
            "day": [i % 7 for i in range(n)],
            "month": groups,
            "temperature": values,
            "temp": values,
        },
        "sensor_data": {"date": days, "timestamp": hours, "temperature": values},
        "data": {"month": hours, "sales": values, "region": groups},
        "penguins": {"bill_dep": values},
    }
    executor = DuckDBExecutor(
        {
            name: DataFrameSource(nw.from_native(pl.DataFrame(columns)), name)
            for name, columns in tables.items()
        }
    )
    yield executor
    executor.cleanup()


@pytest.fixture
def allow_widgets_outside_session(monkeypatch):
    from unittest.mock import MagicMock

    from ipywidgets.widgets.widget import Widget

    monkeypatch.setattr("shinywidgets.register_widget", lambda _id, _w: None)
    monkeypatch.setattr("shinywidgets.output_widget", lambda _id, **_kw: MagicMock())
    # Must be AFTER shinywidgets patches above (importing shinywidgets resets this)
    monkeypatch.setattr(Widget, "_widget_construction_callback", lambda _w: None)


@pytest.mark.ggsql
@pytest.mark.usefixtures("allow_widgets_outside_session")
@pytest.mark.parametrize("query", complete_examples())
def test_ggsql_syntax_reference_complete_examples_render(query, example_executor):
    result = tool_visualize(example_executor, lambda _: None).func(
        ggsql=query, title="Example"
    )
    assert result.error is None
    assert isinstance(result.value, list), "PNG preview failed to render"


def monthly_example() -> str:
    syntax = (PROMPTS_DIR / "ggsql-syntax.md").read_text()
    query = re.search(
        r"\*\*CTE with aggregation and date formatting:\*\*\n```sql\n(.*?)```",
        syntax,
        re.DOTALL,
    )
    assert query is not None
    return query[1]


def render_svg(executor, query: str) -> str:
    reader = ggsql.CachingReader(ExecutorReader(executor))
    return vl_convert.vegalite_to_svg(
        ggsql.VegaLiteWriter().render(reader.execute(query))
    )


@pytest.mark.ggsql
def test_ggsql_syntax_reference_monthly_example_labels_months(example_executor):
    """Label formats don't work on timestamp axes, so the example must use dates."""
    assert "Feb 2024" in render_svg(example_executor, monthly_example())


@pytest.mark.ggsql
def test_ggsql_syntax_reference_monthly_example_labels_months_from_text(tmp_path):
    """SQLite has no date type, so its dates reach ggsql as 'YYYY-MM-DD' text."""
    engine = create_engine(f"sqlite:///{tmp_path / 'orders.db'}")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE orders (order_date TIMESTAMP, amount REAL)")
        conn.exec_driver_sql(
            "INSERT INTO orders VALUES ('2024-01-10 09:30:00', 1), "
            "('2024-02-10 09:30:00', 2), ('2024-03-10 09:30:00', 3)"
        )
    executor = DataSourceExecutor({"orders": SQLAlchemySource(engine, "orders")})
    duckdb_month = "CAST(DATE_TRUNC('month', order_date) AS DATE)"
    sqlite_month = "date(order_date, 'start of month')"
    query = monthly_example()
    assert duckdb_month in query
    assert sqlite_month in (PROMPTS_DIR / "ggsql-syntax.md").read_text()

    svg = render_svg(executor, query.replace(duckdb_month, sqlite_month))

    assert "Feb 2024" in svg


def test_main_prompt_render_includes_ggsql_reference(data_source):
    system_prompt = QueryChatSystemPrompt(
        prompt_template=PROMPTS_DIR / "prompt.md",
        data_source=data_source,
    )

    prompt = system_prompt.render({"visualize"})

    assert "querychat_visualize" in prompt
    assert "## ggsql Syntax Reference" in prompt
    assert "`range` displays interval marks." in prompt
    assert "Column casing in VISUALISE" not in prompt
    assert "ROOM_TYPE" not in prompt
    assert "{{> ggsql-syntax}}" not in prompt


@pytest.fixture
def sample_df():
    return pl.DataFrame(
        {
            "x": [1, 2, 3, 4, 5],
            "y": [10, 20, 15, 25, 30],
            "category": ["A", "B", "A", "B", "A"],
        }
    )


@pytest.fixture
def data_source(sample_df):
    nw_df = nw.from_native(sample_df)
    return DataFrameSource(nw_df, "test_data")


class TestToolVisualize:
    def test_creates_tool(self, data_source):
        callback_data = {}

        def update_fn(data: VisualizeData):
            callback_data.update(data)

        tool = tool_visualize(data_source, update_fn)
        assert tool.name == "querychat_visualize"

    def test_visualize_tool_prompt_mentions_current_ggsql_rules(self):
        doc = read_prompt_template("tool-visualize.md", db_type="DuckDB")

        assert "All data transformations must happen in the `SELECT` clause." in doc
        assert (
            "`VISUALISE` and `MAPPING` accept column names only, not SQL expressions "
            "or functions."
        ) in doc
        assert "Do NOT include `TITLE main => ...` in the query" in doc
        assert (
            "read the error message carefully and retry with a corrected query" in doc
        )
        assert (
            "using `DRAW range` for interval-style marks instead of deprecated "
            "`errorbar`"
        ) in doc

    @pytest.mark.ggsql
    def test_tool_executes_sql_and_renders(self, data_source, monkeypatch):
        callback_data = {}

        def update_fn(data: VisualizeData):
            callback_data.update(data)

        from unittest.mock import MagicMock

        from ipywidgets.widgets.widget import Widget

        monkeypatch.setattr(
            "shinywidgets.register_widget", lambda _widget_id, _chart: None
        )
        monkeypatch.setattr(
            "shinywidgets.output_widget", lambda _widget_id, **_kwargs: MagicMock()
        )
        # Must be AFTER shinywidgets patches above (importing shinywidgets resets this)
        monkeypatch.setattr(Widget, "_widget_construction_callback", lambda _w: None)

        tool = tool_visualize(data_source, update_fn)
        impl = tool.func

        result = impl(
            ggsql="SELECT x, y FROM test_data WHERE x > 2 VISUALISE x, y DRAW point",
            title="Filtered Scatter",
        )

        assert "ggsql" in callback_data
        assert "title" in callback_data
        assert callback_data["title"] == "Filtered Scatter"

        assert isinstance(result, VisualizeResult)
        display = result.extra["display"]
        assert display.full_screen is True
        assert display.open is True

    @pytest.mark.ggsql
    def test_tool_handles_query_without_visualise(self, data_source):
        callback_data = {}

        def update_fn(data: VisualizeData):
            callback_data.update(data)

        tool = tool_visualize(data_source, update_fn)
        impl = tool.func

        result = impl(ggsql="SELECT x, y FROM test_data", title="No Viz")

        assert result.error is not None
        assert "VISUALISE" in str(result.error)

    @pytest.mark.ggsql
    def test_tool_surfaces_upstream_expression_in_visualise_error(self, data_source):
        tool = tool_visualize(data_source, lambda _: None)
        result = tool.func(
            ggsql=(
                "SELECT CAST(x AS DOUBLE) AS x2, y "
                "FROM test_data "
                "VISUALISE CAST(x2 AS DOUBLE) AS x, y "
                "DRAW point"
            ),
            title="Bad Viz",
        )

        assert result.error is not None
        assert "Mappings accept column names only" in str(result.error)
        assert "Move data transformations to the SELECT clause" in str(result.error)

    @pytest.mark.ggsql
    def test_tool_invalid_geom_passes_through_upstream_error(self, data_source):
        tool = tool_visualize(data_source, lambda _: None)
        result = tool.func(
            ggsql="SELECT x FROM test_data VISUALISE x DRAW nope",
            title="Bad Viz",
        )

        assert result.error is not None
        assert "VISUALISE clause was not recognized" in str(result.error)
        assert "Mappings accept column names only" in str(result.error)

    def test_tool_joins_all_upstream_validation_errors(self, data_source, monkeypatch):
        class FakeValidated:
            def has_visual(self):
                return True

            def valid(self):
                return False

            def errors(self):
                return [
                    {"message": "first ggsql error"},
                    {"message": "second ggsql error"},
                ]

        import ggsql

        monkeypatch.setattr(ggsql, "validate", lambda _query: FakeValidated())

        tool = tool_visualize(data_source, lambda _: None)
        result = tool.func(ggsql="SELECT x VISUALISE x DRAW point", title="Bad Viz")

        assert result.error is not None
        assert str(result.error) == "first ggsql error\nsecond ggsql error"

    @pytest.mark.ggsql
    def test_tool_still_rejects_query_without_visualise(self, data_source):
        tool = tool_visualize(data_source, lambda _: None)
        result = tool.func(ggsql="SELECT x, y FROM test_data", title="No Viz")

        assert result.error is not None
        assert "Query must include a VISUALISE clause" in str(result.error)
        assert "Use querychat_query" in str(result.error)


class TestVisualizeResultContent:
    @pytest.mark.ggsql
    def test_result_value_contains_image(self, data_source, monkeypatch):
        from unittest.mock import MagicMock

        from ipywidgets.widgets.widget import Widget

        monkeypatch.setattr("shinywidgets.register_widget", lambda _id, _w: None)
        monkeypatch.setattr(
            "shinywidgets.output_widget", lambda _id, **_kw: MagicMock()
        )
        monkeypatch.setattr(Widget, "_widget_construction_callback", lambda _w: None)

        callback_data = {}

        def update_fn(data: VisualizeData):
            callback_data.update(data)

        tool = tool_visualize(data_source, update_fn)
        result = tool.func(
            ggsql="SELECT x, y FROM test_data VISUALISE x, y DRAW point",
            title="Test Chart",
        )

        assert isinstance(result, VisualizeResult)
        # value should be a list with [str, image content]
        assert isinstance(result.value, list)
        assert len(result.value) == 2
        assert isinstance(result.value[0], str)
        assert getattr(result.value[1], "content_type", None) == "image_inline"
        assert result.value[1].image_content_type == "image/png"
        # model_format must be "as_is" so chatlas passes the list as
        # multimodal content (not stringified) to the LLM provider
        assert result.model_format == "as_is"

    @pytest.mark.ggsql
    def test_result_text_is_minimal(self, data_source, monkeypatch):
        from unittest.mock import MagicMock

        from ipywidgets.widgets.widget import Widget

        monkeypatch.setattr("shinywidgets.register_widget", lambda _id, _w: None)
        monkeypatch.setattr(
            "shinywidgets.output_widget", lambda _id, **_kw: MagicMock()
        )
        monkeypatch.setattr(Widget, "_widget_construction_callback", lambda _w: None)

        tool = tool_visualize(data_source, lambda _: None)
        result = tool.func(
            ggsql="SELECT x, y FROM test_data VISUALISE x, y DRAW point",
            title="Test Chart",
        )

        text_part = result.value[0]
        assert text_part == "Chart displayed with title 'Test Chart'."
        assert "Test Chart" in text_part

    @pytest.mark.ggsql
    def test_png_failure_falls_back_to_text_only(self, data_source, monkeypatch):
        from unittest.mock import MagicMock

        from ipywidgets.widgets.widget import Widget

        monkeypatch.setattr("shinywidgets.register_widget", lambda _id, _w: None)
        monkeypatch.setattr(
            "shinywidgets.output_widget", lambda _id, **_kw: MagicMock()
        )
        monkeypatch.setattr(Widget, "_widget_construction_callback", lambda _w: None)

        def explode(_chart):
            raise RuntimeError("vl-convert failed")

        monkeypatch.setattr("querychat._viz_tools.render_chart_to_png", explode)

        tool = tool_visualize(data_source, lambda _: None)
        result = tool.func(
            ggsql="SELECT x, y FROM test_data VISUALISE x, y DRAW point",
            title="Test Chart",
        )

        # Should still succeed, just text-only
        assert isinstance(result, VisualizeResult)
        assert isinstance(result.value, str)
        assert result.error is None


class TestRenderChartToPng:
    @pytest.mark.ggsql
    def test_simple_chart_returns_bytes(self):
        import altair as alt

        chart = (
            alt.Chart({"values": [{"x": 1, "y": 2}]})
            .mark_point()
            .encode(x="x:Q", y="y:Q")
        )
        from querychat._viz_tools import render_chart_to_png

        result = render_chart_to_png(chart)
        assert isinstance(result, bytes)
        assert result[:8] == b"\x89PNG\r\n\x1a\n"  # PNG magic bytes

    @pytest.mark.ggsql
    def test_compound_chart_returns_bytes(self):
        import altair as alt

        chart = (
            alt.Chart({"values": [{"x": 1, "y": 2, "c": "A"}]})
            .mark_point()
            .encode(x="x:Q", y="y:Q")
            .facet("c:N")
        )
        from querychat._viz_tools import render_chart_to_png

        result = render_chart_to_png(chart)
        assert isinstance(result, bytes)
        assert result[:8] == b"\x89PNG\r\n\x1a\n"
