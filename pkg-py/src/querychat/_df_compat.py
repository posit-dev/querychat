"""
DataFrame compatibility: try polars first, fall back to pandas.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import narwhals.stable.v1 as nw

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.engine import Connection
    from sqlalchemy.sql.elements import TextClause

_INSTALL_MSG = "Install one with: pip install polars  OR  pip install pandas"


def read_sql(query: TextClause, conn: Connection) -> nw.DataFrame:
    try:
        import polars as pl  # pyright: ignore[reportMissingImports]

        return nw.from_native(pl.read_database(query, connection=conn))
    except Exception:  # noqa: S110
        # Catches ImportError for polars, and other errors (e.g., missing pyarrow)
        # Intentional fallback to pandas - no logging needed
        pass

    try:
        import pandas as pd  # pyright: ignore[reportMissingImports]

        return nw.from_native(pd.read_sql_query(query, conn))
    except ImportError:
        pass

    raise ImportError(f"SQLAlchemySource requires 'polars' or 'pandas'. {_INSTALL_MSG}")


def rows_to_frame(columns: list[str], rows: Sequence[Sequence[Any]]) -> nw.DataFrame:
    """Build a DataFrame from database rows."""
    records = [tuple(row) for row in rows]
    try:
        import polars as pl  # pyright: ignore[reportMissingImports]

        return nw.from_native(
            pl.DataFrame(
                records, schema=columns, orient="row", infer_schema_length=None
            )
        )
    except Exception:  # noqa: S110
        # Catches ImportError for polars, and values polars can't represent
        pass

    try:
        import pandas as pd  # pyright: ignore[reportMissingImports]

        return nw.from_native(pd.DataFrame.from_records(records, columns=columns))
    except ImportError:
        pass

    raise ImportError(f"SQLAlchemySource requires 'polars' or 'pandas'. {_INSTALL_MSG}")


def read_csv(path: str) -> nw.DataFrame:
    try:
        import polars as pl  # pyright: ignore[reportMissingImports]

        return nw.from_native(pl.read_csv(path))
    except Exception:  # noqa: S110
        # Catches ImportError for polars, and other errors (e.g., missing pyarrow)
        # Intentional fallback to pandas - no logging needed
        pass

    try:
        import pandas as pd  # pyright: ignore[reportMissingImports]

        return nw.from_native(pd.read_csv(path, compression="gzip"))
    except ImportError:
        pass

    raise ImportError(f"Loading data requires 'polars' or 'pandas'. {_INSTALL_MSG}")
