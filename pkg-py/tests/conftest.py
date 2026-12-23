"""Shared pytest fixtures for querychat unit tests."""

import duckdb
import polars as pl
import pytest

# Strict, so CI fails once a fixed ibis is released and this can be removed.
# For tests that would fail with something other than the original AttributeError
skip_ibis_duckdb2 = pytest.mark.skipif(
    int(duckdb.__version__.split(".")[0]) >= 2,
    reason="https://github.com/ibis-project/ibis/issues/12196",
)

xfail_ibis_duckdb2 = pytest.mark.xfail(
    int(duckdb.__version__.split(".")[0]) >= 2,
    reason="https://github.com/ibis-project/ibis/issues/12196",
    raises=AttributeError,
    strict=True,
)


def _ggsql_render_works() -> bool:
    """Check if ggsql.render_altair() is functional (build can be broken in some envs)."""
    try:
        import ggsql

        df = pl.DataFrame({"x": [1, 2], "y": [3, 4]})
        result = ggsql.render_altair(df, "VISUALISE x, y DRAW point")
        spec = result.to_dict()
        return "$schema" in spec
    except (ValueError, ImportError):
        return False


_ggsql_available = _ggsql_render_works()


def pytest_collection_modifyitems(config, items):
    """Auto-skip tests marked with @pytest.mark.ggsql when ggsql is broken."""
    if _ggsql_available:
        return
    skip = pytest.mark.skip(
        reason="ggsql.render_altair() not functional (build environment issue)"
    )
    for item in items:
        if "ggsql" in item.keywords:
            item.add_marker(skip)


def long_enough_source(marker: str = "placeholder") -> str:
    """Pad `marker` past HANDOFF_MIN_SOURCE_LENGTH so fixtures pass the floor."""
    return f"{marker}\n\n" + "# filler\n" * 40
