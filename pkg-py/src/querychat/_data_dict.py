from __future__ import annotations

import math
import re
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal

import yaml
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ._datasource import format_schema

if TYPE_CHECKING:
    from ._datasource import ColumnMeta
    from ._query_executor import QueryExecutor

YAML_BOOL_TAG = "tag:yaml.org,2002:bool"

DEFINITIONS_HEADING = (
    "Definitions (named calculations, not columns). When a request matches one, "
    "use its expression instead of writing your own, translated to this database's "
    "SQL if needed. Expressions can refer to other definitions by name; replace "
    "those names with their expressions, in parentheses:"
)


class ConstraintAssertion(BaseModel):
    """
    A column constraint expressed as a boolean expression.

    In the data-dict spec, entries in a column's ``constraints`` list are either
    barewords (``primary_key``, ``foreign_key``, ``required``, ``unique``) or
    assertion objects with an ``assert`` expression.

    Parameters
    ----------
    assert_
        The boolean expression (e.g. ``"amount >= 0"``). Populated from the
        YAML key ``assert``.
    language
        The language ``assert`` is written in (``sql``, ``r``, or ``python``).
    description
        Human-readable explanation of the assertion.

    """

    # populate_by_name allows construction with `assert_=` and round-trips
    # through model_dump() (which emits the field name, not the YAML alias)
    model_config = ConfigDict(populate_by_name=True)

    assert_: str = Field(alias="assert")
    language: Literal["sql", "r", "python"] | None = None
    description: str | None = None

    def __str__(self) -> str:
        if self.description:
            return f"{self.assert_} ({self.description})"
        return self.assert_


class ColumnSpec(BaseModel):
    """
    Per-column metadata entry in a :class:`DataDict`.

    Follows the column format of the `data-dict spec
    <https://data-dict.tidyverse.org/spec.html>`_. Only ``name`` is required;
    it is used to match this spec against columns returned by the data source.

    Parameters
    ----------
    name
        Column name as it appears in the data source.
    type
        Type override (e.g. ``"date"``, ``"number(quantity)"``). When
        supplied, this replaces the inferred SQL type in the LLM schema view.
    constraints
        Bareword constraints (``primary_key``, ``required``, ...) and/or
        :class:`ConstraintAssertion` objects, conveyed to the LLM.
    description
        Short description forwarded verbatim to the LLM's schema view.
    details
        Longer narrative about the column, used only in the on-demand
        ``get_schema`` tool response.
    units
        Unit label (e.g. ``"kg"``, ``"USD"``), included in the schema view.
    values
        Valid values for the column, either a list (``[M, F, U]``) or a
        value-to-label map (``{M: Male, F: Female}``). Replaces categorical
        inference for this column — querychat will not query the data source
        for distinct values when this is set. For the map form, the values
        (keys) are used.
    range
        Inclusive ``[min, max]`` bounds; either end may be ``None`` for an
        open range. Replaces live min/max statistics queries when set.
    examples
        Representative sample values shown to the LLM as context.
    label
        Display title for the column.
    time_zone
        Time zone for ``datetime`` columns, shown in the schema view.
    display
        When ``"restricted"``, the column is flagged as not for user-facing
        output.

    """

    name: str
    type: str | None = None
    constraints: list[str | ConstraintAssertion] = []
    description: str | None = None
    details: str | None = None
    units: str | None = None
    values: list[Any] | dict[str, str] | None = None
    range: list[Any] | None = None
    examples: list[Any] | None = None
    label: str | None = None
    time_zone: str | None = None
    display: Literal["restricted"] | None = None

    @field_validator("values", mode="before")
    @classmethod
    def _values_map_keys_are_strings(cls, v: Any) -> Any:
        # YAML parses numeric map keys (e.g. {0: Control, 1: Treatment}) as
        # ints; the spec allows them, so coerce keys to strings.
        if isinstance(v, dict):
            return {str(k): val for k, val in v.items()}
        return v

    @field_validator("range", mode="before")
    @classmethod
    def _range_open_bound_sentinels(cls, v: Any) -> Any:
        # The spec's open-bound sentinels (-.inf/.inf) parse as float
        # infinities; normalize them to None for an open end.
        if isinstance(v, list):
            return [None if isinstance(x, float) and math.isinf(x) else x for x in v]
        return v

    @field_validator("range")
    @classmethod
    def _range_is_two_elements(cls, v: list[Any] | None) -> list[Any] | None:
        if v is not None and len(v) != 2:  # noqa: PLR2004
            raise ValueError(
                "range must be a two-element list [min, max]; "
                "use null (or the spec's -.inf/.inf sentinels) for an open end"
            )
        return v


class DefinitionSpec(BaseModel):
    """
    A named calculation on a table, such as a metric or a filter.

    The LLM is shown the expression and writes the SQL itself, so this is
    guidance rather than a guarantee that the expression is applied exactly.

    Parameters
    ----------
    name
        Name of the definition. Not a column in the table.
    expr
        The calculation, in the `data-dict expression language
        <https://data-dict.tidyverse.org/expressions.html>`_ unless
        ``language`` says otherwise. May refer to other definitions on the same
        table by name.
    language
        The language ``expr`` is written in (``sql``, ``r``, or ``python``).
    label
        Display title for the definition.
    description
        Short description of what the definition means.
    details
        Longer notes about the definition.

    """

    name: str
    expr: str
    language: Literal["sql", "r", "python"] | None = None
    label: str | None = None
    description: str | None = None
    details: str | None = None

    def __str__(self) -> str:
        language = (
            f" (written in {self.language})" if self.language in ("r", "python") else ""
        )
        lines = [f"{self.name}{language}: {self.expr.strip()}"]
        if self.label:
            lines.append(f"  Label: {self.label}")
        if self.description:
            lines.append(f"  Description: {self.description}")
        if self.details:
            lines.append(f"  Details: {' '.join(self.details.split())}")
        return "\n".join(lines)


class TableSpec(BaseModel):
    """
    Metadata for a single table in a :class:`DataDict`.

    Parameters
    ----------
    name
        Table name. Must match a table registered with ``QueryChat``.
    description
        Short description of the table, forwarded to the LLM's schema view.
    details
        Longer narrative shown only in the on-demand ``get_schema`` tool
        response.
    columns
        Per-column specifications. Anything not provided here is filled in
        from the data source where possible.
    label
        Display title for the table.
    constraints
        Table-level assertions conveyed to the LLM in the ``get_schema``
        response.
    definitions
        Named calculations on the table, such as metrics and filters, conveyed
        to the LLM in the ``get_schema`` response.

    """

    name: str
    description: str | None = None
    details: str | None = None
    columns: list[ColumnSpec] = []
    label: str | None = None
    constraints: list[str | ConstraintAssertion] = []
    definitions: list[DefinitionSpec] = []


class RelationshipSpec(BaseModel):
    """
    A declared relationship between two tables.

    Parameters
    ----------
    description
        Human-readable description of the relationship.
    cardinality
        Cardinality string (e.g. ``"one-to-many"``).
    join
        SQL JOIN clause or expression that links the tables.
    aliases
        Alias-to-table map naming the role each join side plays (required
        for self-joins).
    conflicts
        Column names that appear on both sides of the join with different
        meanings.

    """

    description: str | None = None
    cardinality: str | None = None
    join: str
    aliases: dict[str, str] | None = None
    conflicts: list[str] | None = None

    def involves(self, table_name: str) -> bool:
        """Whether the relationship mentions a table."""
        text = " ".join(
            [self.join, self.description or "", *(self.aliases or {}).values()]
        )
        return re.search(rf"(?<!\w){re.escape(table_name)}(?!\w)", text) is not None

    def __str__(self) -> str:
        head = self.join
        if self.cardinality:
            head += f" ({self.cardinality})"
        notes = [self.description] if self.description else []
        if self.aliases:
            aliases = ", ".join(f"{k}={v}" for k, v in self.aliases.items())
            notes.append(f"Aliases: {aliases}.")
        if self.conflicts:
            notes.append(f"Same name, different meaning: {', '.join(self.conflicts)}.")
        return f"{head}: {' '.join(notes)}" if notes else head


_LEGACY_TABLES_MESSAGE = """\
This data dictionary uses an outdated format: `tables` must be a list of
tables, each with a `name` field — not a mapping of name to definition.

    # before
    tables:
      orders:
        columns: [...]

    # after
    tables:
      - name: orders
        columns: [...]

Also changed in the current spec: column `range` is a two-element list
[min, max], and `values` may be a value-to-label map ({M: Male, F: Female}).

Run `data-dict validate-spec <file>` to check the file against the spec:
https://data-dict.tidyverse.org/spec.html
"""

# The first data-dict spec version ever released. A `$version` below this
# is not a real spec version.
_FIRST_SPEC_VERSION = Version("0.1.0")

# The newest data-dict spec version this version of querychat fully
# understands. Files declaring a newer `$version` are still read, on a
# best-effort basis (unknown fields are ignored), with a warning. Bump this
# opportunistically to keep the warning calibrated — it is not a hard gate.
_KNOWN_SPEC_VERSION = Version("0.1.0")


def _check_spec_version(version: Any) -> None:
    if version is None:
        # `$version:` with no value means the same as omitting it
        return
    try:
        parsed = Version(str(version))
    except InvalidVersion:
        parsed = None
    # Old or unreadable files fail hard: we can't establish they're readable,
    # and there is a clear migration path (unlike newer files, which may only
    # use additive features and are read on a best-effort basis below)
    if parsed is None or parsed < _FIRST_SPEC_VERSION:
        raise ValueError(
            f"This data dictionary declares `$version: {version!r}`, which is "
            "not a data-dict spec version this version of querychat can read "
            f"(the first spec version is {_FIRST_SPEC_VERSION}). Update the "
            "file to the current spec — `data-dict validate-spec <file>` "
            "checks a file against the spec: "
            "https://data-dict.tidyverse.org/spec.html"
        )
    if parsed > _KNOWN_SPEC_VERSION:
        warnings.warn(
            f'This data dictionary declares `$version: "{version}"`, which is '
            "newer than the newest data-dict spec version this version of "
            f"querychat fully understands ({_KNOWN_SPEC_VERSION}). The file is "
            "read on a best-effort basis — spec fields querychat doesn't know "
            "about are ignored. If anything looks off, upgrade querychat, or "
            "check the file against the spec with "
            "`data-dict validate-spec <file>`: "
            "https://data-dict.tidyverse.org/spec.html",
            stacklevel=3,
        )


class DataDict(BaseModel):
    """
    A data dictionary providing rich per-table and per-column metadata.

    Pass a ``DataDict`` to ``QueryChat`` (or load one from YAML via
    :meth:`from_yaml`) to give the LLM better context about your data without
    querying the data source for statistics at startup. Files must follow the
    current `data-dict spec <https://data-dict.tidyverse.org/spec.html>`_.

    For columns listed in a ``DataDict``:

    * ``values`` replaces categorical inference (no ``SELECT DISTINCT`` query).
    * ``range`` replaces live min/max statistics queries.
    * ``description`` is forwarded verbatim to the LLM's schema view.

    Whatever the dictionary doesn't provide is filled in from the data source
    where possible.

    Parameters
    ----------
    name
        Short identifier for this dictionary's domain (e.g. ``"sales"``).
        Used as the ``name`` attribute on the ``<data-dict>`` tag in the system
        prompt. When loading from YAML via :meth:`from_yaml`, defaults to the
        file stem if not set explicitly.
    description
        One-line summary of the domain, shown alongside ``name`` in the
        system prompt.
    details
        Longer notes about the domain, also shown in the system prompt.
    tables
        Per-table metadata. Each :class:`TableSpec` has a required ``name``
        that must match a table registered with ``QueryChat``.
    relationships
        Cross-table relationship declarations. Useful context for multi-table
        apps where the LLM needs to know how tables join.
    glossary
        Domain-specific term definitions passed to the LLM as context
        (e.g. ``{"ARR": "Annual Recurring Revenue"}``).

    Examples
    --------
    Load from a YAML file:

    ```python
    from querychat import QueryChat, DataDict

    qc = QueryChat(df, "sales", data_dict=DataDict.from_yaml("data-dict.yaml"))
    ```

    Or pass a path directly and let QueryChat load it:

    ```python
    qc = QueryChat(df, "sales", data_dict="data-dict.yaml")
    ```

    """

    name: str | None = None
    description: str | None = None
    details: str | None = None
    tables: list[TableSpec] = []
    relationships: list[RelationshipSpec] = []
    glossary: dict[str, str] = {}

    @model_validator(mode="before")
    @classmethod
    def _reject_legacy_tables(cls, data: Any) -> Any:
        if isinstance(data, dict) and isinstance(data.get("tables"), dict):
            # ValueError (not TypeError) so pydantic wraps it in ValidationError
            raise ValueError(_LEGACY_TABLES_MESSAGE)  # noqa: TRY004
        return data

    @model_validator(mode="before")
    @classmethod
    def _reject_unsupported_spec_version(cls, data: Any) -> Any:
        if isinstance(data, dict) and "$version" in data:
            _check_spec_version(data["$version"])
        return data

    def get_table(self, table_name: str) -> TableSpec | None:
        """Return the :class:`TableSpec` for ``table_name``, or ``None``."""
        return next((t for t in self.tables if t.name == table_name), None)

    def to_prompt_dict(self) -> dict[str, Any]:
        """Return a filtered dict for the system prompt (excludes per-column details)."""
        result: dict[str, Any] = {}
        if self.name is not None:
            result["name"] = self.name
        if self.description is not None:
            result["description"] = self.description
        if self.details is not None:
            result["details"] = self.details
        if self.tables:
            result["tables"] = {
                t.name: (
                    {
                        k: v
                        for k, v in {
                            "description": t.description,
                            "label": t.label,
                        }.items()
                        if v is not None
                    }
                    or None
                )
                for t in self.tables
            }
        if self.relationships:
            result["relationships"] = [
                {k: v for k, v in rel.model_dump().items() if v is not None}
                for rel in self.relationships
            ]
        if self.glossary:
            result["glossary"] = self.glossary
        return result

    def get_table_schema(
        self,
        table_name: str,
        executor: QueryExecutor,
        categorical_threshold: int,
    ) -> list[ColumnMeta]:
        # Get authoritative column names + types via cheap LIMIT 0
        metas: list[ColumnMeta] = executor.get_column_metas(table_name)

        # Build lookup from data_dict for this table
        table_spec = self.get_table(table_name)
        documented: dict[str, ColumnSpec] = (
            {col.name: col for col in table_spec.columns} if table_spec else {}
        )

        needs_stats: list[ColumnMeta] = []
        for meta in metas:
            spec = documented.get(meta.name)
            if spec is not None:
                apply_column_spec(meta, spec)
            if spec is None or spec_needs_stats(spec):
                needs_stats.append(meta)

        if needs_stats:
            executor.populate_column_stats(
                table_name, needs_stats, categorical_threshold
            )

        return metas

    @classmethod
    def from_yaml(cls, path: Path | str) -> DataDict:
        """
        Load a :class:`DataDict` from a YAML file.

        Parameters
        ----------
        path
            Path to the YAML file.

        """
        path = Path(path)
        with path.open() as f:
            data = yaml.load(f, Loader=DataDictLoader) or {}  # noqa: S506 (SafeLoader subclass)
        dd = cls.model_validate(data)
        if dd.name is None:
            dd = dd.model_copy(update={"name": path.stem})
        return dd


@dataclass
class TableDescription:
    """Everything known about a table, from its data dictionary and live schema."""

    columns: list[ColumnMeta]
    text: str
    """The description to give the LLM."""


def describe_table(
    table_name: str,
    data_dicts: list[DataDict],
    executor: QueryExecutor,
    categorical_threshold: int,
) -> TableDescription:
    """
    Describe a table using the first data dictionary that covers it.

    The data source decides which columns exist, and fills in whatever the
    dictionary doesn't say about them.
    """
    for dd in data_dicts:
        spec = dd.get_table(table_name)
        if spec is not None:
            columns = dd.get_table_schema(table_name, executor, categorical_threshold)
            return TableDescription(columns, format_table_entry(dd, spec, columns))

    columns = executor.get_column_details(table_name, categorical_threshold)
    return TableDescription(columns, format_schema(table_name, columns))


def is_restricted(data_dicts: list[DataDict], table_name: str, column: str) -> bool:
    """Whether a column is marked as not for user-facing output."""
    for dd in data_dicts:
        spec = dd.get_table(table_name)
        if spec is not None:
            return any(
                c.name == column and c.display == "restricted" for c in spec.columns
            )
    return False


def format_table_entry(dd: DataDict, spec: TableSpec, columns: list[ColumnMeta]) -> str:
    sections = [
        format_schema(
            spec.name, columns, description=spec.description, details=spec.details
        )
    ]

    present = {column.name for column in columns}
    missing = [column.name for column in spec.columns if column.name not in present]
    if missing:
        sections.append(
            "Documented in the data dictionary but not present in the table: "
            f"{', '.join(missing)}."
        )

    if spec.constraints:
        lines = [f"- {constraint}" for constraint in spec.constraints]
        sections.append("\n".join(["Table constraints:", *lines]))

    if spec.definitions:
        lines = [f"- {definition}" for definition in spec.definitions]
        sections.append("\n".join([DEFINITIONS_HEADING, *lines]))

    relationships = [r for r in dd.relationships if r.involves(spec.name)]
    if relationships:
        lines = [f"- {relationship}" for relationship in relationships]
        sections.append("\n".join(["Relationships:", *lines]))

    return "\n\n".join(sections)


def spec_needs_stats(spec: ColumnSpec) -> bool:
    """Whether to look in the data for values or a range the dictionary lacks."""
    # Stats would expose real values of restricted columns
    return spec.values is None and spec.range is None and spec.display != "restricted"


def apply_column_spec(meta: ColumnMeta, spec: ColumnSpec) -> None:
    """Overlay a :class:`ColumnSpec` onto a live :class:`ColumnMeta`."""
    for name in ("description", "details", "units", "label", "time_zone", "display"):
        value = getattr(spec, name)
        if value is not None:
            setattr(meta, name, value)
    if spec.type is not None:
        meta.sql_type = spec.type
    if spec.range is not None:
        meta.min_val = spec.range[0]
        meta.max_val = spec.range[1]
    if spec.values is not None:
        if isinstance(spec.values, dict):
            meta.categories = [str(k) for k in spec.values]
            meta.value_labels = dict(spec.values)
        else:
            meta.categories = [str(v) for v in spec.values]
    if spec.constraints:
        meta.constraints = [str(c) for c in spec.constraints]
    if spec.examples is not None and spec.display != "restricted":
        meta.examples = [str(e) for e in spec.examples]


class DataDictLoader(yaml.SafeLoader):
    """
    SafeLoader that only reads ``true``/``false`` as booleans.

    PyYAML follows YAML 1.1, where unquoted Yes/No/On/Off are booleans too,
    which corrupts common enum values and labels.
    """

    yaml_implicit_resolvers: ClassVar = {
        char: [(tag, regex) for tag, regex in resolvers if tag != YAML_BOOL_TAG]
        for char, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }


DataDictLoader.add_implicit_resolver(
    YAML_BOOL_TAG, re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)
