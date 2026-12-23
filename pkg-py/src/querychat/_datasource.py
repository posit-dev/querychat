from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Generic, Literal, cast

import duckdb
import narwhals.stable.v1 as nw
from narwhals.stable.v1.typing import IntoDataFrameT, IntoFrameT
from sqlalchemy import column as sa_column
from sqlalchemy import func, inspect, select, text
from sqlalchemy import table as sa_table
from sqlalchemy.sql import sqltypes

from ._df_compat import read_sql, rows_to_frame
from ._snowflake import (
    discover_semantic_views,
    format_semantic_views,
)
from ._utils import as_narwhals, check_query

if TYPE_CHECKING:
    import ibis
    import polars as pl
    from ibis.backends.sql import SQLBackend
    from ibis.expr.datatypes import DataType as IbisDataType
    from ibis.expr.types import NumericColumn, StringColumn, StringScalar
    from sqlalchemy.engine import Connection, Engine


class MissingColumnsError(ValueError):
    """Raised when a query result is missing required columns."""


@dataclass
class ColumnMeta:
    """Metadata for a single column in a schema."""

    name: str
    """Column name."""

    sql_type: str
    """SQL type name (e.g., 'INTEGER', 'TEXT', 'DATE')."""

    kind: Literal["numeric", "text", "date", "other"]
    """Column category for determining what stats to collect."""

    min_val: Any = None
    """Minimum value for numeric/date columns."""

    max_val: Any = None
    """Maximum value for numeric/date columns."""

    categories: list[str] = field(default_factory=list)
    """Unique values for text columns below the categorical threshold."""

    description: str | None = None
    """Optional human-readable description of the column."""

    details: str | None = None
    """Longer notes about the column, from the data dictionary."""

    units: str | None = None
    """Unit label (e.g. 'kg', 'USD')."""

    constraints: list[str] = field(default_factory=list)
    """Free-text constraints (e.g. 'non-negative')."""

    examples: list[str] = field(default_factory=list)
    """Sample values from the data dictionary (withheld when restricted)."""

    value_labels: dict[str, str] | None = None
    """Optional value -> label map from map-form `values` in the data dictionary."""

    display: str | None = None
    """Set to 'restricted' for columns not intended for user-facing output."""

    label: str | None = None
    """Display title from the data dictionary."""

    time_zone: str | None = None
    """Time zone for datetime columns, from the data dictionary."""


RESTRICTED_NOTE = "[restricted: do not display in user-facing output]"

MAX_SCHEMA_EXAMPLES = 5
"""Maximum number of data-dict example values shown per column in schema text."""


def format_schema(
    table_name: str,
    columns: list[ColumnMeta],
    *,
    description: str | None = None,
    details: str | None = None,
) -> str:
    """Format column metadata into schema string."""
    lines = [f"Table: {table_name}"]
    if description:
        lines.append(f"Description: {description}")
    if details:
        lines.append(f"Details: {details}")
    lines.append("Columns:")
    for col in columns:
        lines.extend(format_column(col))
    return "\n".join(lines)


def format_column(col: ColumnMeta) -> list[str]:
    header = f"- {col.name} ({col.sql_type})"
    if col.units:
        header += f" [{col.units}]"
    lines = [header]

    if col.display == "restricted":
        lines.append(f"  {RESTRICTED_NOTE}")
    if col.label:
        lines.append(f"  Label: {col.label}")
    if col.time_zone:
        lines.append(f"  Time zone: {col.time_zone}")
    if col.description:
        lines.append(f"  Description: {col.description}")
    if col.details:
        lines.append(f"  Details: {' '.join(col.details.split())}")
    if col.constraints:
        lines.append(f"  Constraints: {', '.join(col.constraints)}")
    if col.kind in ("numeric", "date") and (
        col.min_val is not None or col.max_val is not None
    ):
        # Open-ended bounds (allowed by the data-dict spec) render as '?'
        lo = col.min_val if col.min_val is not None else "?"
        hi = col.max_val if col.max_val is not None else "?"
        lines.append(f"  Range: {lo} to {hi}")
    elif col.categories:
        cats = ", ".join(f"'{v}'" for v in col.categories)
        lines.append(f"  Categorical values: {cats}")
    if col.value_labels:
        labels = ", ".join(f"{k}={v}" for k, v in col.value_labels.items())
        lines.append(f"  Labels: {labels}")
    if col.examples:
        shown = col.examples[:MAX_SCHEMA_EXAMPLES]
        more = (
            f" … ({len(col.examples) - MAX_SCHEMA_EXAMPLES} more)"
            if len(col.examples) > MAX_SCHEMA_EXAMPLES
            else ""
        )
        lines.append(f"  Examples: {', '.join(shown)}{more}")

    return lines


# -- Shared DuckDB schema helpers ------------------------------------------------
# Used by DataFrameSource and PinSource (both backed by DuckDB connections).


def duckdb_column_meta(name: str, duckdb_type: Any) -> ColumnMeta:
    """Create ColumnMeta from a DuckDB type descriptor."""
    t = str(duckdb_type).upper()

    kind: Literal["numeric", "text", "date", "other"]
    if "INT" in t:
        kind, sql_type = "numeric", "INTEGER"
    elif any(s in t for s in ("FLOAT", "DOUBLE", "DECIMAL", "NUMERIC")):
        kind, sql_type = "numeric", "FLOAT"
    elif "BOOL" in t:
        kind, sql_type = "other", "BOOLEAN"
    elif t == "DATE":
        kind, sql_type = "date", "DATE"
    elif "TIMESTAMP" in t:
        kind, sql_type = "date", "TIMESTAMP"
    elif t == "TIME":
        kind, sql_type = "other", "TIME"
    elif any(s in t for s in ("VARCHAR", "TEXT", "STRING")):
        kind, sql_type = "text", "TEXT"
    else:
        kind, sql_type = "other", t

    return ColumnMeta(name=name, sql_type=sql_type, kind=kind)


def quote_identifier(name: str) -> str:
    """Return ``name`` as a double-quoted SQL identifier."""
    return '"' + name.replace('"', '""') + '"'


def first_row_sql(query: str) -> str:
    """Wrap a query to return only its first row."""
    # The newlines keep a trailing `--` comment from swallowing the wrapper
    return f"SELECT * FROM (\n{query}\n) AS subquery LIMIT 1"


def lookup_values_sql(
    table_name: str, column: str, search: str | None, limit: int
) -> str:
    """Build SQL for a column's distinct values containing every word in ``search``."""
    col = quote_identifier(column)
    conditions = [f"{col} IS NOT NULL"]
    for word in search_words(search):
        pattern = like_pattern(word).replace("'", "''")
        conditions.append(f"LOWER({col}) LIKE LOWER('{pattern}') ESCAPE '!'")
    return (
        f"SELECT DISTINCT {col} AS value FROM {quote_identifier(table_name)} "
        f"WHERE {' AND '.join(conditions)} ORDER BY 1 LIMIT {limit}"
    )


def lookup_range_sql(table_name: str, column: str) -> str:
    """Build SQL for a column's minimum and maximum."""
    col = quote_identifier(column)
    return (
        f"SELECT MIN({col}) AS min_value, MAX({col}) AS max_value "
        f"FROM {quote_identifier(table_name)}"
    )


def search_words(search: str | None) -> list[str]:
    return (search or "").split()


def like_pattern(word: str) -> str:
    """Build a LIKE pattern matching ``word`` literally, using ``!`` as the escape."""
    return "%" + re.sub(r"([!%_])", r"!\1", word) + "%"


def values_from_result(result: Any) -> list[str]:
    """Read the values from a one-column lookup result."""
    return [str(row[0]) for row in as_narwhals(result).rows()]


def range_from_result(result: Any) -> tuple[Any, Any]:
    """Read the minimum and maximum from a one-row lookup result."""
    rows = as_narwhals(result).rows()
    # Some backends return no rows when aggregating an empty table
    if not rows:
        return None, None
    low, high = rows[0]
    # pandas represents a missing minimum as NaN or NaT, which don't equal themselves
    if low is None or low != low:  # noqa: PLR0124
        return None, None
    return low, high


def duckdb_column_stats(
    conn: duckdb.DuckDBPyConnection,
    table_name: str,
    columns: list[ColumnMeta],
    categorical_threshold: int,
) -> None:
    """Populate min/max/categories on ColumnMeta list using DuckDB SQL."""
    select_parts = []
    for col in columns:
        quoted = f'"{col.name}"'
        if col.kind in ("numeric", "date"):
            select_parts.append(f'MIN({quoted}) as "{col.name}__min"')
            select_parts.append(f'MAX({quoted}) as "{col.name}__max"')
        elif col.kind == "text":
            select_parts.append(f'COUNT(DISTINCT {quoted}) as "{col.name}__nunique"')

    if not select_parts:
        return

    try:
        stats_query = (
            f"SELECT {', '.join(select_parts)} FROM {quote_identifier(table_name)}"
        )
        result = conn.execute(stats_query).fetchone()
        if not result:
            return
        col_names_list = [desc[0] for desc in conn.description]
        stats = dict(zip(col_names_list, result, strict=False))
    except Exception:
        return

    for col in columns:
        if col.kind in ("numeric", "date"):
            col.min_val = stats.get(f"{col.name}__min")
            col.max_val = stats.get(f"{col.name}__max")

    categorical_cols = [
        col
        for col in columns
        if col.kind == "text"
        and (nunique := stats.get(f"{col.name}__nunique"))
        and nunique <= categorical_threshold
    ]

    try:
        for col in categorical_cols:
            cat_result = conn.execute(
                f'SELECT DISTINCT "{col.name}" FROM {quote_identifier(table_name)} '
                f'WHERE "{col.name}" IS NOT NULL ORDER BY "{col.name}"'
            ).fetchall()
            col.categories = [str(row[0]) for row in cat_result]
    except Exception:  # noqa: S110
        pass


def duckdb_lock_down(conn: duckdb.DuckDBPyConnection) -> None:
    """Lock down a DuckDB connection to prevent LLM-generated SQL from accessing external resources."""
    conn.execute("""
SET allow_community_extensions = false;
SET allow_unsigned_extensions = false;
SET autoinstall_known_extensions = false;
SET autoload_known_extensions = false;
SET enable_external_access = false;
SET disabled_filesystems = 'LocalFileSystem';
SET lock_configuration = true;
    """)


class DataSource(ABC, Generic[IntoFrameT]):
    """
    An abstract class defining the interface for data sources used by QueryChat.

    This class is generic over the DataFrame type returned by execute_query,
    test_query, and get_data methods.

    Attributes
    ----------
    table_name
        Name of the table to be used in SQL queries.

    """

    table_name: str

    @abstractmethod
    def get_db_type(self) -> str:
        """Name for the database behind the SQL execution."""
        ...

    @abstractmethod
    def get_schema(self, *, categorical_threshold: int) -> str:
        """
        Return schema information about the table as a string.

        Parameters
        ----------
        categorical_threshold
            Maximum number of unique values for a text column to be considered
            categorical

        Returns
        -------
        :
            A string containing the schema information in a format suitable for
            prompting an LLM about the data structure

        """
        ...

    @abstractmethod
    def get_column_metas(self) -> list[ColumnMeta]:
        """Return column names and types without running stats queries."""
        ...

    def populate_column_stats(
        self, columns: list[ColumnMeta], categorical_threshold: int
    ) -> None:
        """
        Populate min/max/categories on the given ColumnMeta list in place.

        Does nothing by default. Sources whose data is already in memory
        override this; for others, gathering stats could scan an entire remote
        table.
        """

    def lookup_values(
        self, column: str, *, search: str | None = None, limit: int
    ) -> list[str]:
        """
        Return a text column's distinct, non-null values in sorted order.

        Parameters
        ----------
        column
            Name of the column.
        search
            Keep only values containing every whitespace-separated word in this
            text, ignoring case.
        limit
            Maximum number of values to return.

        """
        sql = lookup_values_sql(self.table_name, column, search, limit)
        return values_from_result(self.execute_query(sql))

    def lookup_range(self, column: str) -> tuple[Any, Any]:
        """Return a column's minimum and maximum, or ``(None, None)`` if it has no values."""
        sql = lookup_range_sql(self.table_name, column)
        return range_from_result(self.execute_query(sql))

    def fetch_rows(self, query: str, limit: int) -> nw.DataFrame:
        """Run a query and return at most its first ``limit`` rows."""
        return as_narwhals(self.execute_query(query)).head(limit)

    def query_has_rows(self, query: str, *, require_all_columns: bool = False) -> bool:
        """Validate a query like ``test_query()``, and return whether it matched any rows."""
        result = self.test_query(query, require_all_columns=require_all_columns)
        return as_narwhals(result).shape[0] > 0

    @abstractmethod
    def execute_query(self, query: str) -> IntoFrameT:
        """
        Execute SQL query and return results.

        Parameters
        ----------
        query
            SQL query to execute

        Returns
        -------
        :
            Query results

        """
        ...

    @abstractmethod
    def test_query(
        self, query: str, *, require_all_columns: bool = False
    ) -> IntoFrameT:
        """
        Test SQL query by fetching only one row.

        Parameters
        ----------
        query
            SQL query to test
        require_all_columns
            If True, validates that result includes all original table columns.
            Additional computed columns are allowed.

        Returns
        -------
        :
            Query results with at most one row

        Raises
        ------
        MissingColumnsError
            If require_all_columns is True and result is missing required columns

        """
        ...

    @abstractmethod
    def get_data(self) -> IntoFrameT:
        """
        Return the unfiltered data.

        Returns
        -------
        :
            The complete dataset

        """
        ...

    @abstractmethod
    def cleanup(self) -> None:
        """
        Release resources this data source created.

        Only resources querychat created are closed here (for example the
        in-memory DuckDB connection a ``DataFrameSource`` opens). Connections,
        engines, and backends passed in by the caller are never closed; their
        lifecycle stays with the caller.
        """

    def get_data_description(self) -> str:
        """
        Get a human-readable data description for the system prompt.

        Subclasses may override this to provide metadata-derived descriptions
        (e.g., pin title/description). The default returns an empty string.
        """
        return ""

    def get_semantic_views_description(self) -> str:
        """Get information about semantic views (if any) for the system prompt."""
        return ""


class DataFrameSource(DataSource[IntoDataFrameT]):
    """A DataSource implementation that wraps a DataFrame using DuckDB."""

    _df: nw.DataFrame
    _df_lib: str

    def __init__(self, df: nw.DataFrame, table_name: str):
        """
        Initialize with a DataFrame.

        Parameters
        ----------
        df
            A narwhals DataFrame
        table_name
            Name of the table in SQL queries

        """
        self._df = df
        self.table_name = table_name

        # Track the native backend for returning results in the same format
        native_namespace = nw.get_native_namespace(df)
        self._df_lib = native_namespace.__name__

        self._conn = duckdb.connect(database=":memory:")
        # NOTE: if native representation is polars, pyarrow is required for registration
        self._conn.register(table_name, self._df.to_native())
        duckdb_lock_down(self._conn)

        # Store original column names for validation
        self._colnames = list(self._df.columns)

    def get_db_type(self) -> str:
        """
        Get the database type.

        Returns
        -------
        :
            The string "DuckDB"

        """
        return "DuckDB"

    def get_schema(self, *, categorical_threshold: int) -> str:
        """
        Generate schema information from DataFrame.

        Parameters
        ----------
        categorical_threshold
            Maximum number of unique values for a text column to be considered
            categorical

        Returns
        -------
        :
            String describing the schema

        """
        metas = self.get_column_metas()
        self.populate_column_stats(metas, categorical_threshold)
        return format_schema(self.table_name, metas)

    def get_column_metas(self) -> list[ColumnMeta]:
        result = self._conn.execute(f'SELECT * FROM "{self.table_name}" LIMIT 0')
        return [duckdb_column_meta(desc[0], desc[1]) for desc in result.description]

    def populate_column_stats(
        self, columns: list[ColumnMeta], categorical_threshold: int
    ) -> None:
        duckdb_column_stats(self._conn, self.table_name, columns, categorical_threshold)

    def execute_query(self, query: str) -> IntoDataFrameT:
        """
        Execute query using DuckDB.

        Returns results in the same format as the input DataFrame (polars or pandas).

        Parameters
        ----------
        query
            SQL query to execute

        Returns
        -------
        :
            Query results as native DataFrame (polars or pandas, matching input)

        Raises
        ------
        UnsafeQueryError
            If the query starts with a disallowed SQL operation

        """
        check_query(query)
        result = self._conn.sql(query)
        return self._convert_result(result)

    def _convert_result(self, result: duckdb.DuckDBPyRelation) -> IntoDataFrameT:
        """
        Convert DuckDB result to the appropriate native DataFrame type.

        The returned type matches the input DataFrame's library (polars, pandas, or
        pyarrow). The cast is safe because we detect the library at init time and
        return results in the same format.
        """
        native_df: Any
        if self._df_lib == "polars":
            native_df = result.pl()
        elif self._df_lib == "pandas":
            native_df = result.df()
        elif self._df_lib == "pyarrow":
            native_df = result.to_arrow_table()
        else:
            raise ValueError(
                f"Unsupported DataFrame backend: '{self._df_lib}'. "
                "Supported backends are: polars, pandas, pyarrow"
            )
        return cast("IntoDataFrameT", native_df)

    def test_query(
        self, query: str, *, require_all_columns: bool = False
    ) -> IntoDataFrameT:
        """
        Test query by fetching only one row.

        Parameters
        ----------
        query
            SQL query to test
        require_all_columns
            If True, validates that result includes all original table columns

        Returns
        -------
        :
            Query results with at most one row

        Raises
        ------
        UnsafeQueryError
            If the query starts with a disallowed SQL operation
        MissingColumnsError
            If require_all_columns is True and result is missing required columns

        """
        check_query(query)
        result = self._conn.sql(first_row_sql(query))
        native_result = self._convert_result(result)

        if require_all_columns:
            wrapped = nw.from_native(native_result)
            result_columns = set(wrapped.columns)
            original_columns_set = set(self._colnames)
            missing_columns = original_columns_set - result_columns

            if missing_columns:
                missing_list = ", ".join(f"'{col}'" for col in sorted(missing_columns))
                original_list = ", ".join(f"'{col}'" for col in self._colnames)
                raise MissingColumnsError(
                    f"Query result missing required columns: {missing_list}. "
                    f"The query must return all original table columns. "
                    f"Original columns: {original_list}"
                )

        return native_result

    def get_data(self) -> IntoDataFrameT:
        """
        Return the unfiltered data as a DataFrame.

        Returns
        -------
        :
            The complete dataset as native DataFrame (polars or pandas, matching input)

        """
        return self._df.to_native()

    def register_into(
        self, conn: duckdb.DuckDBPyConnection, table_name: str | None = None
    ) -> None:
        """
        Register this DataFrame in a shared DuckDB connection.

        Internal hook for joining a shared DuckDB executor. The caller owns
        ``conn`` and locks it down once all tables are registered.
        """
        # NOTE: if native representation is polars, pyarrow is required for registration
        conn.register(table_name or self.table_name, self.get_data())

    def cleanup(self) -> None:
        """
        Close the DuckDB connection.

        Returns
        -------
        None

        """
        if self._conn:
            self._conn.close()


class SQLAlchemySource(DataSource[nw.DataFrame]):
    """
    A DataSource implementation that supports multiple SQL databases via
    SQLAlchemy.

    Supports various databases including PostgreSQL, MySQL, SQLite, Snowflake,
    and Databricks.
    """

    def __init__(
        self,
        engine: Engine,
        table_name: str,
    ):
        """
        Initialize with a SQLAlchemy engine.

        Parameters
        ----------
        engine
            SQLAlchemy engine
        table_name
            Name of the table to query

        """
        self._engine = engine
        self.table_name = table_name

        # Validate table exists
        inspector = inspect(self._engine)
        if not inspector.has_table(table_name):
            raise ValueError(f"Table '{table_name}' not found in database")

        # Store column info for schema generation
        self._columns_info = inspector.get_columns(table_name)
        self._colnames = [col["name"] for col in self._columns_info]

    def get_db_type(self) -> str:
        """
        Get the database type.

        Returns the specific database type (e.g., POSTGRESQL, MYSQL, SQLITE) by
        inspecting the SQLAlchemy engine. Removes " SQL" suffix if present.
        """
        return self._engine.dialect.name.upper().replace(" SQL", "")

    @property
    def engine(self) -> Engine:
        """The SQLAlchemy engine for this data source."""
        return self._engine

    def get_schema(self, *, categorical_threshold: int) -> str:
        """
        Generate schema information from database table.

        Parameters
        ----------
        categorical_threshold
            Maximum number of unique values for a text column to be considered
            categorical

        Returns
        -------
        :
            String describing the schema

        """
        metas = self.get_column_metas()
        self.populate_column_stats(metas, categorical_threshold)
        return format_schema(self.table_name, metas)

    def get_column_metas(self) -> list[ColumnMeta]:
        return [
            self._make_column_meta(col["name"], col["type"])
            for col in self._columns_info
        ]

    def populate_column_stats(
        self, columns: list[ColumnMeta], categorical_threshold: int
    ) -> None:
        self._add_column_stats(columns, categorical_threshold)

    def lookup_values(
        self, column: str, *, search: str | None = None, limit: int
    ) -> list[str]:
        # SQLAlchemy Core renders quoting and row limits for each dialect
        col = sa_column(column)
        query = (
            select(col).select_from(sa_table(self.table_name)).where(col.is_not(None))
        )
        for word in search_words(search):
            query = query.where(
                func.lower(col).like(func.lower(like_pattern(word)), escape="!")
            )
        query = query.distinct().order_by(col).limit(limit)
        with self._get_connection() as conn:
            return [str(value) for value in conn.execute(query).scalars()]

    def lookup_range(self, column: str) -> tuple[Any, Any]:
        col = sa_column(column)
        query = select(func.min(col), func.max(col)).select_from(
            sa_table(self.table_name)
        )
        with self._get_connection() as conn:
            low, high = conn.execute(query).one()
        return low, high

    def fetch_rows(self, query: str, limit: int) -> nw.DataFrame:
        check_query(query)
        with self._get_connection() as conn:
            result = conn.execution_options(stream_results=True).execute(text(query))
            return rows_to_frame(list(result.keys()), result.fetchmany(limit))

    def get_semantic_views_description(self) -> str:
        """Get information about semantic views (if any) for the system prompt."""
        if self._engine.dialect.name.lower() != "snowflake":
            return ""
        views = discover_semantic_views(self._engine)
        return format_semantic_views(views)

    @staticmethod
    def _make_column_meta(name: str, sa_type: sqltypes.TypeEngine) -> ColumnMeta:
        """Create ColumnMeta from SQLAlchemy type."""
        kind: Literal["numeric", "text", "date", "other"]

        if isinstance(
            sa_type, (sqltypes.Integer, sqltypes.BigInteger, sqltypes.SmallInteger)
        ):
            kind = "numeric"
            sql_type = "INTEGER"
        elif isinstance(sa_type, sqltypes.Float):
            kind = "numeric"
            sql_type = "FLOAT"
        elif isinstance(sa_type, sqltypes.Numeric):
            kind = "numeric"
            sql_type = "NUMERIC"
        elif isinstance(sa_type, (sqltypes.String, sqltypes.Text, sqltypes.Enum)):
            kind = "text"
            sql_type = "TEXT"
        elif isinstance(sa_type, sqltypes.Date):
            kind = "date"
            sql_type = "DATE"
        elif isinstance(sa_type, sqltypes.DateTime):
            kind = "date"
            sql_type = "TIMESTAMP"
        elif isinstance(sa_type, sqltypes.Time):
            kind = "date"
            sql_type = "TIME"
        elif isinstance(sa_type, sqltypes.Boolean):
            kind = "other"
            sql_type = "BOOLEAN"
        else:
            kind = "other"
            sql_type = sa_type.__class__.__name__.upper()

        return ColumnMeta(name=name, sql_type=sql_type, kind=kind)

    def _add_column_stats(
        self,
        columns: list[ColumnMeta],
        categorical_threshold: int,
    ) -> None:
        """Add min/max/categories to column metadata using SQL queries."""
        # Build aggregate expressions for stats query
        select_parts = []
        for col in columns:
            if col.kind in ("numeric", "date"):
                select_parts.append(f"MIN({col.name}) as {col.name}__min")
                select_parts.append(f"MAX({col.name}) as {col.name}__max")
            elif col.kind == "text":
                select_parts.append(
                    f"COUNT(DISTINCT {col.name}) as {col.name}__nunique"
                )

        if not select_parts:
            return

        # Execute stats query
        stats = {}
        try:
            stats_query = text(
                f"SELECT {', '.join(select_parts)} FROM {self.table_name}"
            )
            with self._get_connection() as conn:
                result = conn.execute(stats_query).fetchone()
                if result:
                    stats = dict(zip(result._fields, result, strict=False))
        except Exception:
            return  # Fall back to no statistics if query fails

        # Populate min/max for numeric/date columns
        for col in columns:
            if col.kind in ("numeric", "date"):
                col.min_val = stats.get(f"{col.name}__min")
                col.max_val = stats.get(f"{col.name}__max")

        # Find text columns that qualify as categorical
        categorical_cols = [
            col
            for col in columns
            if col.kind == "text"
            and (nunique := stats.get(f"{col.name}__nunique"))
            and nunique <= categorical_threshold
        ]

        if not categorical_cols:
            return

        # Fetch categorical values in a single UNION query
        self._fetch_categorical_values(categorical_cols)

    def _fetch_categorical_values(self, columns: list[ColumnMeta]) -> None:
        """Fetch unique values for categorical columns."""
        union_parts = [
            f"SELECT '{col.name}' as col_name, {col.name} as value "
            f"FROM {self.table_name} WHERE {col.name} IS NOT NULL "
            f"GROUP BY {col.name}"
            for col in columns
        ]

        try:
            query = text(" UNION ALL ".join(union_parts))
            with self._get_connection() as conn:
                results = conn.execute(query).fetchall()

                # Group values by column
                values_by_col: dict[str, list[str]] = {}
                for col_name, value in results:
                    values_by_col.setdefault(col_name, []).append(str(value))

                # Assign to columns
                for col in columns:
                    if col.name in values_by_col:
                        col.categories = sorted(set(values_by_col[col.name]))
        except Exception:  # noqa: S110
            pass  # Skip categorical values if query fails

    def execute_query(self, query: str) -> nw.DataFrame:
        """
        Execute SQL query and return results as DataFrame.

        Parameters
        ----------
        query
            SQL query to execute

        Returns
        -------
        :
            Query results as narwhals DataFrame

        Raises
        ------
        UnsafeQueryError
            If the query starts with a disallowed SQL operation

        """
        check_query(query)
        with self._get_connection() as conn:
            return read_sql(text(query), conn)

    def test_query(
        self, query: str, *, require_all_columns: bool = False
    ) -> nw.DataFrame:
        """
        Test query by fetching only one row.

        Parameters
        ----------
        query
            SQL query to test
        require_all_columns
            If True, validates that result includes all original table columns

        Returns
        -------
        :
            Query results with at most one row

        Raises
        ------
        UnsafeQueryError
            If the query starts with a disallowed SQL operation
        MissingColumnsError
            If require_all_columns is True and result is missing required columns

        """
        check_query(query)
        with self._get_connection() as conn:
            # Use read_sql with limit to get at most one row
            limit_query = first_row_sql(query)
            try:
                result = read_sql(text(limit_query), conn)
            except Exception:
                # If LIMIT syntax doesn't work, fall back to regular read and take first row
                result = read_sql(text(query), conn).head(1)

            if require_all_columns:
                result_columns = set(result.columns)
                original_columns_set = set(self._colnames)
                missing_columns = original_columns_set - result_columns

                if missing_columns:
                    missing_list = ", ".join(
                        f"'{col}'" for col in sorted(missing_columns)
                    )
                    original_list = ", ".join(f"'{col}'" for col in self._colnames)
                    raise MissingColumnsError(
                        f"Query result missing required columns: {missing_list}. "
                        f"The query must return all original table columns. "
                        f"Original columns: {original_list}"
                    )

            return result

    def get_data(self) -> nw.DataFrame:
        """
        Return the unfiltered data as a DataFrame.

        Returns
        -------
        :
            The complete dataset as narwhals DataFrame

        """
        return self.execute_query(f"SELECT * FROM {self.table_name}")

    def _get_connection(self) -> Connection:
        """Get a connection to use for queries."""
        return self._engine.connect()

    def cleanup(self) -> None:
        """
        No-op: the SQLAlchemy engine is owned by the caller.

        Dispose it yourself with ``engine.dispose()`` when your application
        shuts down.
        """


class PolarsLazySource(DataSource["pl.LazyFrame"]):
    """
    A DataSource implementation for Polars LazyFrames.

    Keeps data lazy throughout the query pipeline. Results from execute_query()
    are LazyFrames that can be chained with additional operations before
    collecting.
    """

    table_name: str

    def __init__(self, lf: nw.LazyFrame, table_name: str):
        """
        Initialize with a narwhals LazyFrame wrapping a Polars LazyFrame.

        Parameters
        ----------
        lf
            A narwhals LazyFrame (wrapping a Polars LazyFrame)
        table_name
            Name of the table in SQL queries

        """
        import polars as pl

        self.table_name = table_name

        # Get native Polars LazyFrame for SQLContext
        self._lf: pl.LazyFrame = lf.to_native()
        if not isinstance(self._lf, pl.LazyFrame):
            raise TypeError(f"Expected Polars LazyFrame, got {type(self._lf).__name__}")

        self._ctx = pl.SQLContext({table_name: self._lf})

        # Cache schema (no data collection needed)
        self._schema = self._lf.collect_schema()
        self._colnames = list(self._schema.keys())

    def get_db_type(self) -> str:
        """Get the database type."""
        return "Polars"

    def get_schema(self, *, categorical_threshold: int) -> str:
        """Generate schema information from LazyFrame using lazy aggregates."""
        metas = self.get_column_metas()
        self.populate_column_stats(metas, categorical_threshold)
        return format_schema(self.table_name, metas)

    def get_column_metas(self) -> list[ColumnMeta]:
        return [
            self._make_column_meta(name, dtype) for name, dtype in self._schema.items()
        ]

    def populate_column_stats(
        self, columns: list[ColumnMeta], categorical_threshold: int
    ) -> None:
        self._add_column_stats(columns, self._lf, categorical_threshold)

    def lookup_values(
        self, column: str, *, search: str | None = None, limit: int
    ) -> list[str]:
        import polars as pl

        value = pl.col("value")
        lf = self._lf.select(pl.col(column).cast(pl.String).alias("value"))
        lf = lf.filter(value.is_not_null())
        for word in search_words(search):
            lf = lf.filter(
                value.str.to_lowercase().str.contains(word.lower(), literal=True)
            )
        return values_from_result(lf.unique().sort("value").head(limit))

    def lookup_range(self, column: str) -> tuple[Any, Any]:
        import polars as pl

        return range_from_result(
            self._lf.select(
                pl.col(column).min().alias("min_value"),
                pl.col(column).max().alias("max_value"),
            )
        )

    def fetch_rows(self, query: str, limit: int) -> nw.DataFrame:
        return as_narwhals(self.execute_query(query).head(limit))

    def execute_query(self, query: str) -> pl.LazyFrame:
        """
        Execute SQL query and return results as LazyFrame.

        Parameters
        ----------
        query
            SQL query to execute

        Returns
        -------
        :
            Query results as a native Polars LazyFrame

        """
        check_query(query)
        return self._ctx.execute(query)

    def test_query(
        self, query: str, *, require_all_columns: bool = False
    ) -> pl.LazyFrame:
        """
        Test SQL query validity by executing and validating.

        Parameters
        ----------
        query
            SQL query to test
        require_all_columns
            If True, validates that result includes all original table columns

        Returns
        -------
        :
            Query results as a Polars LazyFrame

        """
        lf, _ = self._collect_first_row(query, require_all_columns=require_all_columns)
        # Return the original LazyFrame (not the collected test result)
        return lf

    def query_has_rows(self, query: str, *, require_all_columns: bool = False) -> bool:
        _, collected = self._collect_first_row(
            query, require_all_columns=require_all_columns
        )
        return collected.height > 0

    def _collect_first_row(
        self, query: str, *, require_all_columns: bool
    ) -> tuple[pl.LazyFrame, pl.DataFrame]:
        """Validate a query, returning its full lazy result and its first row."""
        check_query(query)

        lf = self._ctx.execute(query)

        # Collect one row to catch runtime errors (e.g., division by zero)
        collected = self._ctx.execute(first_row_sql(query)).collect()

        if require_all_columns:
            result_columns = set(collected.columns)
            missing = set(self._colnames) - result_columns
            if missing:
                missing_list = ", ".join(f"'{c}'" for c in sorted(missing))
                original_list = ", ".join(f"'{c}'" for c in self._colnames)
                raise MissingColumnsError(
                    f"Query result missing required columns: {missing_list}. "
                    f"The query must return all original table columns. "
                    f"Original columns: {original_list}"
                )

        return lf, collected

    def get_data(self) -> pl.LazyFrame:
        """
        Return the unfiltered data as a LazyFrame.

        Returns
        -------
        :
            The original native Polars LazyFrame

        """
        return self._lf

    def cleanup(self) -> None:
        """Clean up resources (no-op for Polars)."""

    @staticmethod
    def _make_column_meta(name: str, dtype: pl.DataType) -> ColumnMeta:
        import polars as pl

        if dtype.is_numeric():
            kind = "numeric"
            sql_type = "INTEGER" if dtype.is_integer() else "FLOAT"
        elif dtype in (pl.String, pl.Categorical, pl.Enum):
            kind = "text"
            sql_type = "TEXT"
        elif dtype == pl.Date:
            kind = "date"
            sql_type = "DATE"
        elif dtype == pl.Datetime:
            kind = "date"
            sql_type = "TIMESTAMP"
        elif dtype == pl.Boolean:
            kind = "other"
            sql_type = "BOOLEAN"
        elif dtype == pl.Time:
            kind = "other"
            sql_type = "TIME"
        else:
            kind = "other"
            sql_type = "TEXT"

        return ColumnMeta(name=name, sql_type=sql_type, kind=kind)

    @staticmethod
    def _add_column_stats(
        columns: list[ColumnMeta],
        lf: pl.LazyFrame,
        categorical_threshold: int,
    ) -> None:
        import polars as pl

        # Build aggregation expressions based on column kinds
        agg_exprs: list[pl.Expr] = []
        for col in columns:
            if col.kind in ("numeric", "date"):
                agg_exprs.append(pl.col(col.name).min().alias(f"{col.name}__min"))
                agg_exprs.append(pl.col(col.name).max().alias(f"{col.name}__max"))
            elif col.kind == "text":
                agg_exprs.append(
                    pl.col(col.name).n_unique().alias(f"{col.name}__nunique")
                )

        if not agg_exprs:
            return

        # First scan: collect all aggregate statistics
        stats = lf.select(agg_exprs).collect().row(0, named=True)

        # Add min/max for numeric/date columns
        for col in columns:
            if col.kind in ("numeric", "date"):
                col.min_val = stats.get(f"{col.name}__min")
                col.max_val = stats.get(f"{col.name}__max")

        # Find text columns that qualify as categorical
        categorical_cols = [
            col
            for col in columns
            if col.kind == "text"
            and (nunique := stats.get(f"{col.name}__nunique"))
            and nunique <= categorical_threshold
        ]

        if not categorical_cols:
            return

        # Second scan: batch collect unique values for all categorical columns
        unique_exprs = [
            pl.col(col.name).drop_nulls().unique().implode().alias(col.name)
            for col in categorical_cols
        ]
        unique_row = lf.select(unique_exprs).collect().row(0, named=True)

        for col in categorical_cols:
            col.categories = unique_row[col.name]


class IbisSource(DataSource["ibis.Table"]):
    """
    A DataSource implementation for Ibis Tables.

    Keeps queries lazy - results from execute_query() are Ibis Tables
    that can be chained with additional operations before collecting.
    """

    _table: ibis.Table
    _backend: SQLBackend
    table_name: str

    def __init__(self, table: ibis.Table, table_name: str):
        from ibis.backends.sql import SQLBackend

        self._table = table
        self.table_name = table_name
        self._schema = table.schema()

        backend = table.get_backend()
        if not isinstance(backend, SQLBackend):
            raise TypeError(
                f"Expected SQL backend, got {type(backend).__name__}. "
                "IbisSource only supports SQL backends."
            )
        self._backend = backend

        colnames = self._schema.names
        if not isinstance(colnames, (tuple, list)):
            raise TypeError(
                f"Expected schema names to be a tuple or list, got {type(colnames).__name__}"
            )
        self._colnames = list(colnames)

    def get_db_type(self) -> str:
        return self._backend.name

    @property
    def backend(self) -> SQLBackend:
        """The Ibis SQL backend for this data source."""
        return self._backend

    def get_schema(self, *, categorical_threshold: int) -> str:
        metas = self.get_column_metas()
        self.populate_column_stats(metas, categorical_threshold)
        return format_schema(self.table_name, metas)

    def get_column_metas(self) -> list[ColumnMeta]:
        return [
            self._make_column_meta(name, dtype) for name, dtype in self._schema.items()
        ]

    def populate_column_stats(
        self, columns: list[ColumnMeta], categorical_threshold: int
    ) -> None:
        self._add_column_stats(columns, self._table, categorical_threshold)

    def lookup_values(
        self, column: str, *, search: str | None = None, limit: int
    ) -> list[str]:
        import ibis

        col = cast("StringColumn", self._table[column])
        conditions = [col.notnull()]
        for word in search_words(search):
            pattern = cast("StringScalar", ibis.literal(word)).lower()
            conditions.append(col.lower().contains(pattern))
        # Filter before projecting: the predicates must belong to the relation
        # being filtered, else Snowflake (ibis >= 12) raises IntegrityError.
        values = self._table.filter(conditions).select(value=col).distinct()
        return values_from_result(values.order_by("value").limit(limit))

    def lookup_range(self, column: str) -> tuple[Any, Any]:
        col = cast("NumericColumn", self._table[column])
        return range_from_result(
            self._table.aggregate(min_value=col.min(), max_value=col.max())
        )

    def fetch_rows(self, query: str, limit: int) -> nw.DataFrame:
        import pyarrow as pa

        # Stop reading after enough rows instead of adding `.limit()`, which
        # would nest the query in a subquery, where some databases ignore its
        # ORDER BY.
        reader = self.execute_query(query).to_pyarrow_batches(chunk_size=limit)
        batches: list[pa.RecordBatch] = []
        remaining = limit
        for batch in reader:
            batches.append(batch.slice(0, remaining))
            remaining -= batches[-1].num_rows
            if remaining == 0:
                break
        rows = pa.Table.from_batches(batches, schema=reader.schema)
        return as_narwhals(rows.to_pandas())

    def get_semantic_views_description(self) -> str:
        """Get information about semantic views (if any) for the system prompt."""
        if self._backend.name.lower() != "snowflake":
            return ""
        views = discover_semantic_views(self._backend)
        return format_semantic_views(views)

    @staticmethod
    def _make_column_meta(name: str, dtype: IbisDataType) -> ColumnMeta:
        """Create ColumnMeta from an ibis dtype."""
        kind: Literal["numeric", "text", "date", "other"]
        if dtype.is_numeric():
            kind = "numeric"
            sql_type = "INTEGER" if dtype.is_integer() else "FLOAT"
        elif dtype.is_string():
            kind = "text"
            sql_type = "TEXT"
        elif dtype.is_date():
            kind = "date"
            sql_type = "DATE"
        elif dtype.is_timestamp():
            kind = "date"
            sql_type = "TIMESTAMP"
        elif dtype.is_boolean():
            kind = "other"
            sql_type = "BOOLEAN"
        elif dtype.is_time():
            kind = "other"
            sql_type = "TIME"
        else:
            kind = "other"
            sql_type = "TEXT"

        return ColumnMeta(name=name, sql_type=sql_type, kind=kind)

    @staticmethod
    def _add_column_stats(
        columns: list[ColumnMeta],
        table: ibis.Table,
        categorical_threshold: int,
    ) -> None:
        """Add min/max/categories to column metadata using ibis aggregates."""
        agg_exprs = []
        for col in columns:
            if col.kind in ("numeric", "date"):
                agg_exprs.append(table[col.name].min().name(f"{col.name}__min"))
                agg_exprs.append(table[col.name].max().name(f"{col.name}__max"))
            elif col.kind == "text":
                agg_exprs.append(table[col.name].nunique().name(f"{col.name}__nunique"))

        if not agg_exprs:
            return

        stats_nw = as_narwhals(table.aggregate(agg_exprs).execute())
        # Some backends return empty results for aggregations on empty tables
        if stats_nw.shape[0] == 0:
            return
        stats = dict(zip(stats_nw.columns, stats_nw.row(0), strict=True))

        for col in columns:
            if col.kind in ("numeric", "date"):
                col.min_val = stats.get(f"{col.name}__min")
                col.max_val = stats.get(f"{col.name}__max")

        categorical_cols = [
            col
            for col in columns
            if col.kind == "text"
            and (nunique := stats.get(f"{col.name}__nunique"))
            and nunique <= categorical_threshold
        ]

        if not categorical_cols:
            return

        # Batch all categorical value queries into a single UNION query
        import ibis

        subqueries: list[ibis.Table] = []
        for col in categorical_cols:
            # Filter before projecting: the predicate must belong to the
            # relation being filtered, else Snowflake (ibis >= 12) raises
            # IntegrityError.
            subq = (
                table.filter(table[col.name].notnull())
                .select(
                    ibis.literal(col.name).name("_col_name"),
                    table[col.name].cast("string").name("_value"),
                )
                .distinct()
            )
            subqueries.append(subq)

        combined = ibis.union(*subqueries)

        result_nw = as_narwhals(combined.execute())
        for col in categorical_cols:
            col_values = (
                result_nw.filter(nw.col("_col_name") == col.name)
                .get_column("_value")
                .to_list()
            )
            col.categories = col_values

    def execute_query(self, query: str) -> ibis.Table:
        """
        Execute SQL query and return results as an Ibis Table (lazy).

        Parameters
        ----------
        query
            SQL query to execute

        Returns
        -------
        :
            Query results as an Ibis Table

        Raises
        ------
        UnsafeQueryError
            If the query starts with a disallowed SQL operation

        """
        check_query(query)
        return self._backend.sql(query)

    def test_query(
        self, query: str, *, require_all_columns: bool = False
    ) -> ibis.Table:
        """
        Test SQL query validity by executing and validating.

        Parameters
        ----------
        query
            SQL query to test
        require_all_columns
            If True, validates that result includes all original table columns

        Returns
        -------
        :
            Query results as an Ibis Table

        Raises
        ------
        UnsafeQueryError
            If the query starts with a disallowed SQL operation
        MissingColumnsError
            If require_all_columns is True and result is missing required columns

        """
        result, _ = self._collect_first_row(
            query, require_all_columns=require_all_columns
        )
        return result

    def query_has_rows(self, query: str, *, require_all_columns: bool = False) -> bool:
        _, collected = self._collect_first_row(
            query, require_all_columns=require_all_columns
        )
        return collected.shape[0] > 0

    def _collect_first_row(
        self, query: str, *, require_all_columns: bool
    ) -> tuple[ibis.Table, nw.DataFrame]:
        """Validate a query, returning its full lazy result and its first row."""
        check_query(query)

        result = self._backend.sql(query)

        # Collect one row to validate and catch runtime errors
        collected = as_narwhals(result.limit(1))

        if require_all_columns:
            result_columns = set(collected.columns)
            missing = set(self._colnames) - result_columns
            if missing:
                missing_list = ", ".join(f"'{c}'" for c in sorted(missing))
                original_list = ", ".join(f"'{c}'" for c in self._colnames)
                raise MissingColumnsError(
                    f"Query result missing required columns: {missing_list}. "
                    f"The query must return all original table columns. "
                    f"Original columns: {original_list}"
                )

        return result, collected

    def get_data(self) -> ibis.Table:
        return self._table

    def cleanup(self) -> None:
        """
        Clean up resources (no-op for Ibis).

        The Ibis backend connection is owned by the caller and should be
        closed by calling `backend.disconnect()` when appropriate.
        """
