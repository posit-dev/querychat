# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## Unreleased

### New features

* Data dictionaries now support more of the data-dict spec: table-level assertion `constraints`, column `label`, `time_zone`, and `examples`, and relationship `aliases`/`conflicts`. Labels from value-to-label maps are shown to the LLM alongside the raw values, so it can interpret codes without writing them into SQL incorrectly. Columns marked `display: restricted` are hidden from the schema card shown to users (the LLM still sees them, marked as restricted). (#331)

* **Faster iterative visualization, and support for layer-level data sources.** Visualization queries now execute as a whole through `ggsql.CachingReader`: the underlying SQL runs against your data source once and the result is memoized for the chat session, so re-rendering a chart with a different encoding no longer re-queries the source (a win for remote databases especially). Visualization layers can also draw from other relations in the query — e.g. raw points from the final `SELECT` with a summary line from a CTE — via `DRAW ... MAPPING ... FROM <source>`. Caching can be tuned or disabled with the `GGSQL_CACHE_TTL`, `GGSQL_CACHE_MAX_BYTES`, and `GGSQL_CACHE_DISABLED` environment variables. (#321)

* In apps without the `"query"` tool, the LLM can now look up a column's values or range before filtering, instead of guessing how a value is spelled. It sees up to 20 values at a time, so leave out any columns that the LLM shouldn't see.

* When a dashboard filter matches no rows, the LLM is now told so, and can correct the filter instead of presenting an empty dashboard as a success.

* The `"query"` tool now sends the LLM at most 50 rows, and tells it when there were more. Previously, a broad query could send an entire table.

### Breaking changes

* `DataDict` now follows the current [data-dict spec](https://data-dict.tidyverse.org/spec.html): `tables` is a list of tables each with a `name` field (previously a mapping of name to definition), column `range` is a two-element `[min, max]` list, `values` may be a value-to-label map, and `constraints` may include assertion objects. Files written in the older mapping format, or with a `$version` that is invalid or predates the first spec version, fail with a descriptive error explaining how to update. Files declaring a `$version` newer than the spec version querychat understands are still read on a best-effort basis (unknown fields are ignored), with a warning. (#316)

* The schemas of SQLAlchemy, Ibis, and Polars LazyFrame sources no longer include value ranges and categorical values, since finding them required scanning the whole table. The LLM looks values up when it needs them, or you can provide them in a `data_dict`. Data frames and pins are unchanged.

* querychat now requires Python 3.11 or later, matching duckdb 2.0.

### Bug fixes

* Data dictionary `details` now reach the LLM, for the dictionary as a whole and for tables and columns. Previously they were silently ignored.

* The LLM is now told when a data dictionary documents a column that isn't in the table, so it doesn't write queries against it.

* Data dictionary columns now match the database's even if they're written in a different case (e.g. `order_id` in the dictionary and `ORDER_ID` in Snowflake). Previously they were ignored, including `display: restricted`.

* A data dictionary `range` on a column stored as text, such as dates in SQLite, now reaches the LLM.

* `/handoff` now makes use of your `data_dict`. Previously, generated dashboards and reports didn't take its descriptions, values, or relationships into account.

* When you document a column without giving its `values` or `range`, the LLM still sees the ones found in the data. Previously, adding just a `description` hid them.

* Unquoted `Yes`/`No`/`On`/`Off` in a data dictionary (e.g. `values: [Yes, No]`) are now read as text. Previously they were read as booleans, so the LLM was told the column contained `'True'` and `'False'`.

* Chats about large database tables no longer get stuck on "Fetch schemas", which could take many minutes.

* With Ibis tables, each query the LLM runs is now executed once instead of three times.

* Values in pandas `category` columns now reach the LLM as they appear in your data. Previously they were upper-cased, so filters on them matched nothing.

* Filters that contain their own `LIMIT` or end in a SQL comment no longer fail to validate for data frames.

* querychat now works with duckdb 2.0. Previously, querying polars or pyarrow data failed with `AttributeError: 'DuckDBPyConnection' object has no attribute 'pl'` (or `'fetch_arrow_table'`). ibis tables backed by duckdb still need `duckdb<2` until [ibis adds support](https://github.com/ibis-project/ibis/issues/12196).

* JSON pins now fall back to `pin_read()` when DuckDB's JSON extension cannot be installed or loaded, including on builds that disable extension loading. Native DuckDB JSON reading is retained when the extension is available.

* Fixed SQL code blocks (the visualization footer's "Show Query" editor and the data drawer's SQL editor) rendering illegibly in dark mode — light syntax-highlighted text on a forced light background. The code panel background now adapts to the app's color mode. (#329)

* Charts over time periods (e.g. monthly totals) fail less often and label dates correctly, since the LLM is now told to convert timestamps to dates.

## [0.9.0] - 2026-09-13

### New features

* One chat can now use **multiple pins, or pins mixed with data frames**: the tables are combined behind the scenes so the LLM can join and filter across all of them. (#312)

### Breaking changes

* **Safer multi-user apps:** `.server(data_source=)` now applies to that user's session only, instead of modifying the shared `QueryChat` instance. Concurrent sessions (e.g. per-user database connections on Posit Connect) no longer interfere with each other's data or greetings, and each session's data source is cleaned up when it ends. (#300, #302, #303, #304, #308)

* **Simpler cleanup rule:** `cleanup()` now closes only what querychat itself created. If you pass your own SQLAlchemy engine, `cleanup()` no longer disposes it — dispose it yourself on shutdown. Connections querychat creates for you (data frames, pins, default chat clients) are still closed automatically.

### Changes

* Adding a *new* table with `add_table()`/`add_tables()` after a session has started now warns instead of raising; running sessions keep their tables and new sessions see the addition. Replacing or removing an existing table after a session has started still raises.

* Calling `cleanup()` while a session is running no longer closes that session's `.server(client=...)` chat client; it is closed when the session ends.

### Bug fixes

* `add_table()` and `server(data_source=, table_name=)` now reject a `DataSource` whose own `table_name` doesn't match the registration name, instead of failing later with confusing query errors.

* A rejected `add_table()`/`add_tables()` call after a session has started no longer warns about a late change that never took effect. (#311)

## [0.8.0] - 2026-09-12

### New features

* New `/handoff` slash command: turn selected query and visualization results from your chat session into a downloadable Quarto dashboard, Shiny app, or marimo notebook — with AI-assisted revision and bundled data. Handoffs survive chat history restores and Shiny bookmarks.

* New `.page()` method (Core and Express) for full-window, "chat-first" apps, built on `shinychat.page_chat()`. The chat owns the page, with optional navigation pages, sidebars, and a drawer; reactive data views can live on secondary pages via `shinychat.chat_nav_panel()`.

  ```python
  qc = QueryChat(titanic(), "titanic")
  app_ui = qc.page("Titanic Explorer")  # Core
  ```

* `QueryChat.app()` is now chat-first: it builds on `.page()`, with the SQL editor and data table in a drawer that auto-opens when the LLM runs a query (including on bookmark/history restore).

* Restored the `data_source` parameter (and added `table_name`) on `QueryChat.server()`, matching R's `$server(data_source = )`. This supports creating the data source inside the server function — e.g. per-user database connections on Posit Connect. Concurrent sessions no longer clobber each other's data sources or greetings. (#300)

  ```python
  qc = QueryChat(None, table_name="my_table")

  def server(input, output, session):
      qc.server(data_source=conn.table("my_table"), client=chat_client)
  ```

* `QueryChat.cleanup()` now also closes the chat client, releasing provider resources (HTTP connections, database sessions) — but only when querychat created the client itself; a user-supplied `chatlas.Chat` is never closed. In long-lived apps, call `qc.cleanup()` on shutdown. Clients created from a spec passed to `.server(client=...)` are closed automatically when the Shiny session ends.

### Changes

* The `"visualize"` tool is now enabled by default (`tools=("filter", "query", "visualize")`). If the `viz` extra isn't installed, the tool is skipped with a warning instead of raising an `ImportError`.

### Bug fixes

* `server(data_source=)` now cleans up the data source it replaces on the first call — when no other session can still be using it — matching the long-standing `add_table(replace=True)` behavior; only subsequent sessions' registrations leave cleanup to the source's creator. (#300)

* Fixed a phantom scrollbar that could let containers holding the chat (e.g. a bslib sidebar created with `qc.sidebar()`) scroll past the chat's bottom edge.

## [0.7.0] - 2026-07-10

### New features

* `QueryChat()` now supports **multiple related tables**. Register additional tables with `add_table()` and the LLM can reason across all of them — joins, cross-table filters, aggregations. Per-table reactive state (`df()`, `sql()`, `title()`) is accessible via `qc_vals.table("name")` on the value returned by `server()`. For SQLAlchemy engines and Ibis backends, `add_tables()` registers all tables (or a named subset) in a single call. (#195)

  ```python
  qc = QueryChat(orders_df, "orders")
  qc.add_table(customers_df, "customers")

  # Or, register all tables from a SQLAlchemy engine or Ibis backend at once:
  qc = QueryChat()
  qc.add_tables(engine)       # SQLAlchemy engine
  qc.add_tables(ibis_backend) # Ibis backend

  qc_vals = qc.server()
  qc_vals.table("orders").df()
  qc_vals.table("customers").sql()
  ```

* A new **`DataDict`** type — integrating with the [data-dict](https://data-dict.tidyverse.org/) spec — lets you annotate tables and columns with plain-English descriptions loaded from a YAML file. This is the preferred way to provide additional context for the data, especially when multiple tables are relevant. The LLM receives these descriptions when it fetches the schema, helping it interpret ambiguous or domain-specific column names without any extra prompting. (#195)

  ```python
  QueryChat(data_dict="data_dict.yaml")
  ```

* Conversation history is now enabled by default. `QueryChat`/`QueryChatExpress` keep a user's chat around across page reloads and browser sessions, backed by shinychat's history support. The default `restore_mode="browser"` stores the active conversation in the browser's localStorage, but you can pass `history=shinychat.types.HistoryOptions(restore_mode="url")` to restore via a plain, shareable URL instead, or `restore_mode="bookmark"` to fold the conversation into a full Shiny bookmark. Disable with `history=False`.

* File attachments are now enabled by default in the Shiny chat UI. Users can attach images, PDFs, and text files to their messages and the LLM will receive them. Disable with `allow_attachments=False` in `mod_ui()` or `QueryChat.ui()`. (#253)

* Added `PinSource`, a data source for chatting with datasets pinned to a [pins](https://pins.rstudio.com/) board. Works with parquet, CSV, JSON, and Arrow pins, and uses the pin's title, description, and tags as the default data description. Install the optional dependency with `pip install querychat[pins]`. (#246)

* The SQL panel in `.app()` is now an editable code editor. Users can tweak the generated SQL directly and apply it with Ctrl/Cmd+Enter or by clicking away — no extra button required. The editor stays in sync when the LLM updates the query or the active table changes. (#265)

### Improvements

* Chat greetings now use shinychat's greeting API (requires shinychat >= 0.4.0). A provided `greeting` renders instantly when the app loads, and when no `greeting` is given one is generated on demand — now **schema-aware**, so it can describe the data it's about to help you explore — without being added to the conversation history. Generated greetings are preserved across bookmark/restore. Tables passed to `QueryChat()` are described in the greeting automatically; opt additional tables in with `include_in_greeting=True` on `add_table()`/`add_tables()`, or fine-tune which tables and which template the greeting uses via `qc.greeter`. (#249, #261)

* The system prompt is now lighter: full schema is no longer embedded upfront. Instead the LLM fetches per-table schema on demand via the new `querychat_get_schema` tool — and only when it needs to. When a `DataDict` is provided, the tool skips columns that already have descriptions, so the LLM only pays for what isn't already documented. (#195)

* The query tool result card now starts collapsed by default. Users can still expand it to see the SQL query and results. Set `QUERYCHAT_TOOL_DETAILS=expanded` to restore the previous behavior. (#239)

* Fixed `data_description` and `extra_instructions` being HTML-escaped in the system prompt. Special characters like `<`, `>`, and `&` in developer-provided descriptions and instructions are now passed to the LLM verbatim. (#258)

### Breaking Changes

* The `data_source` property has been removed. Use `qc.table("name").data_source` to read a table's data source, and `qc.add_table(df, "name", replace=True)` to replace it. The `data_source` parameter to `server()` (Shiny) has also been removed; call `add_table()` before `server()` instead. (#195)

* `.app()`'s `bookmark_store` parameter has been removed. Pass `history=shinychat.types.HistoryOptions(restore_mode="bookmark")` to get the same shareable-bookmark behavior; any other `history` value disables Shiny-level bookmarking for the generated app. `.app()` defaults to `restore_mode="bookmark"` when no `history` is set anywhere, so existing `.app()` callers keep working without changes. Note this default is a storage-mechanism change, not just a rename: the old default (`bookmark_store="url"`) encoded the entire bookmark state in the URL itself, requiring no server storage; the new default requires server-side bookmark storage (`bookmark_store="server"`), with just a short state ID in the URL. Deployments that relied on `.app()` being fully stateless should pass `history=False` or a non-bookmark `HistoryOptions()`.

### Deprecated

* `.server()`'s and `QueryChatExpress`'s `enable_bookmarking` parameter is deprecated in favor of `history`. Pass `history=shinychat.types.HistoryOptions(restore_mode="bookmark")` instead of `enable_bookmarking=True` for the equivalent behavior.

## [0.6.1] - 2026-05-26

### New features

* Added stream cancellation support. A stop button now appears during LLM streaming, allowing users to cancel in-progress responses by clicking it or pressing Escape. Cancellation is enabled by default and can be disabled via `enable_cancel=False` in the UI. (#241)

### Improvements

* The `tools` parameter now uses `"filter"` as the preferred name (instead of `"update"`) for the dashboard-filtering tool group. The default is now `("filter", "query")`. The legacy name `"update"` is still accepted everywhere. (#222)
* Suggestion prompts now render more reliably as interactive cards across LLM providers. (#236, #238)
* Bumped minimum `ggsql` version to >=0.3.2. (#233)

## [0.6.0] - 2026-05-06

### New features

* Added a `"visualize"` tool that lets the LLM create inline Altair charts from natural language requests using [ggsql](https://github.com/posit-dev/ggsql) — a SQL extension for declarative data visualization. Include it via `tools=("query", "visualize")` (or alongside `"filter"`; `"update"` remains a legacy alias). Charts render inline in the chat with fullscreen support, a "Show Query" toggle, and Save as PNG/SVG. Install the optional dependencies with `pip install querychat[viz]`. (#219)

* `QueryChat()` now supports deferred chat client initialization. Pass `client=` to `server()` to provide a session-scoped chat client, enabling use cases where API credentials are only available at session time (e.g., Posit Connect managed OAuth tokens). When no `client` is specified anywhere, querychat resolves a sensible default from the `QUERYCHAT_CLIENT` environment variable (or `"openai"`). (#205)

* Added support for Snowflake Semantic Views. When connected to Snowflake (via SQLAlchemy or Ibis), querychat automatically discovers available Semantic Views and includes their definitions in the system prompt. This helps the LLM generate correct queries using the `SEMANTIC_VIEW()` table function with certified business metrics and dimensions. (#200)

* The `querychat_query` tool now accepts an optional `collapsed` parameter. When `collapsed=True`, the result card starts collapsed so preparatory or exploratory queries don't clutter the conversation. The LLM is guided to use this automatically when running queries before a visualization.

### Improvements

* When a custom `prompt_template` is provided that doesn't contain Mustache references to `{{schema}}`, the expensive `get_schema()` call is now skipped entirely. This allows users with large databases to avoid slow startup by providing their own prompt that includes schema information inline (or omits it). (#208)

## [0.5.1] - 2026-01-23

### New features

* `QueryChat()` now supports deferred data source initialization for Shiny Core applications. Pass `data_source=None` at initialization time, then provide the actual data source via the `data_source` parameter of `server()` or by setting the `data_source` property. This enables use cases where the data source depends on session-specific authentication or per-user database connections. (#202)

## [0.5.0] - 2026-01-16

### New features

* Added support for Gradio, Dash, and Streamlit web frameworks in addition to Shiny. Import from the new submodules:
  * `from querychat.gradio import QueryChat`
  * `from querychat.dash import QueryChat`
  * `from querychat.streamlit import QueryChat`

Each framework's `QueryChat` provides `.app()` for quick standalone apps and `.ui()` for custom layouts. Install framework dependencies with pip extras: `pip install querychat[gradio]`, `pip install querychat[dash]`, or `pip install querychat[streamlit]`. (#190)

* `QueryChat()` gains support for more data sources:
  * `polars.LazyFrame`: queries execute lazily via `polars.SQLContext`. In this case, `.df()` et al. methods will return a `polars.LazyFrame`. (#191)
  * `ibis.Table`: queries execute lazily via the Ibis backend's SQL interface (DuckDB, PostgreSQL, BigQuery, etc.). In this case, `.df()` et al. methods will return an `ibis.Table`. (#193)
  * `pyarrow.Table`: queries execute in-memory via `duckdb`. In this case, `.df()` et al. methods will return a `pyarrow.Table`. (#196)

### Improvements

* Improved typing support for return types on `.df()` et al. (#196)

### Changes

* `DataFrameSource` methods now (once again) return the input DataFrame type (e.g., `pandas.DataFrame`) instead of `nw.DataFrame`. (#196)

## [0.4.0] - 2026-01-14

### Breaking Changes

* Methods like `execute_query()`, `get_data()`, and `df()` now return a `narwhals.DataFrame` instead of a `pandas.DataFrame`. This allows querychat to drop its `pandas` dependency, and for you to use any `narwhals`-compatible dataframe of your choosing.
  * If this breaks existing code, note you can call `.to_native()` on the new dataframe value to get your `pandas` dataframe back.
  * Note that `polars` or `pandas` will be needed to realize a `sqlalchemy` connection query as a dataframe. Install with `pip install querychat[pandas]` or `pip install querychat[polars]`

### New features

* Added `PolarsLazySource` to support Polars LazyFrames as data sources. Data stays lazy until the render boundary, enabling efficient handling of large datasets. Pass a `polars.LazyFrame` directly to `QueryChat()` and queries will be executed lazily via Polars' SQLContext.

* `QueryChat.console()` was added to launch interactive console-based chat sessions with your data source, with persistent conversation state across invocations. (#168)

* `QueryChat.client()` can now create standalone querychat-enabled chat clients with configurable tools and callbacks, enabling use outside of Shiny applications. (#168)

* The tools used in a `QueryChat` chatbot are now configurable. Use the new `tools` parameter of `QueryChat()` to select either or both `"query"` or `"update"` tools. Choose `tools=["update"]` if you only want QueryChat to be able to update the dashboard (useful when you want to be 100% certain that the LLM will not see _any_ raw data). (#168)

* `QueryChat.sidebar()`, `QueryChat.ui()`, and `QueryChat.server()` now support an optional `id` parameter to create multiple chat instances from a single `QueryChat` object. (#172)

### Improvements

* The update tool now requires that the SQL query returns all columns from the original data source, ensuring that the dashboard can display the complete data frame after filtering or sorting. If the query does not return all columns, an informative error message will be provided. (#180)

* Obvious SQL keywords that lead to data modification (e.g., `INSERT`, `UPDATE`, `DELETE`, `DROP`, etc.) are now prohibited in queries run via the query tool or update tool, to prevent accidental data changes. If such keywords are detected, an informative error message will be provided. (#180)

## [0.3.0] - 2025-12-10

### Breaking Changes

* The entire functional API (i.e., `init()`, `sidebar()`, `server()`, etc) has been hard deprecated in favor of a simpler OOP-based API. Namely, the new `QueryChat()` class is now the main entry point (instead of `init()`) and has methods to replace old functions (e.g., `.sidebar()`, `.server()`, etc). (#101)

* The `.sql()` method now returns `None` instead of `""` (empty string) when no query has been set, aligning with the behavior of `.title()` for consistency. Most code using the `or` operator or `req()` for falsy checks will continue working without changes. Code that explicitly checks `sql() == ""` should be updated to use falsy checks (`if not sql()`) or explicit null checks (`if sql() is None`). (#146)

### New features

* New `QueryChat.app()` method enables quicker/easier chatting with a dataset. (#104)

* Enabled bookmarking by default in both `.app()` and `.server()` methods. In latter case, you'll need to also specify the `bookmark_store` (either in `shiny.App()` or `shiny.express.app_opts()`) for it to take effect. (#104)

* The current SQL query and title can now be programmatically set through the `.sql()` and `.title()` methods of `QueryChat()`. (#98, #101)

* New `querychat.data` module provides sample datasets (`titanic()` and `tips()`) to make it easier to get started without external dependencies. (#118)

* Added a `.generate_greeting()` method to help you create a greeting message for your querychat bot. (#87)

* Added `querychat_reset_dashboard()` tool for easily resetting the dashboard filters when asked by the user. (#81)

### Improvements

* Added rich tool UI support using shinychat development version and chatlas >= 0.11.1. (#67)

* querychat's system prompt and tool descriptions were rewritten for clarity and future extensibility. (#90)

* Tool detail cards can now be expanded or collapsed by default when querychat runs a query or updates the dashboard via the `QUERYCHAT_TOOL_DETAILS` environment variable. Valid values are `"expanded"`, `"collapsed"`, or `"default"`. (#137)

## [0.2.2] - 2025-09-04

* Fixed another issue with data sources that aren't already narwhals DataFrames (#83)

## [0.2.1] - 2025-09-04

* Fixed an issue with the query tool when used with SQLAlchemy data sources. (@npelikan #79)

## [0.2.0] - 2025-09-02

* `querychat.init()` now accepts a `client` argument, replacing the previous `create_chat_callback` argument. (#60)

  The `client` can be:

  * a `chatlas.Chat` object,
  * a function that returns a `chatlas.Chat` object,
  * or a provider-model string, e.g. `"openai/gpt-4.1"`, to be passed to `chatlas.ChatAuto()`.

  If `client` is not provided, querychat will use the `QUERYCHAT_CLIENT` environment variable, which should be a provider-model string. If the envvar is not set, querychat uses OpenAI with the default model from `chatlas.ChatOpenAI()`.

* `querychat.ui()` now adds a `.querychat` class to the chat container and `querychat.sidebar()` adds a `.querychat-sidebar` class to the sidebar, allowing for easier customization via CSS. (#68)

## [0.1.0] - 2025-05-24

This first release of the `querychat` package.
