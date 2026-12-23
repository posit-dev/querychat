#' Pin Source
#'
#' @description
#' A DataSource implementation that reads data from a
#' [pins](https://pins.rstudio.com/) board. When the `"duckdb"` engine is used
#' and the pin type is one DuckDB can read natively (parquet, CSV, JSON), the
#' data is loaded directly from the cached pin files into DuckDB without
#' deserializing into R. JSON pins use this path when DuckDB's JSON extension
#' is loaded or can be installed and loaded; otherwise, they are deserialized
#' via `pin_read()`. For other pin types (e.g. RDS), or when the `"sqlite"`
#' engine is used, the data is also deserialized via `pin_read()` and must produce
#' a data frame (or tibble), which is then registered with the chosen engine
#' just like [DataFrameSource].
#'
#' When loaded into DuckDB, the connection's external file access is locked
#' down so that LLM-generated SQL cannot reach the filesystem.
#'
#' Multiple pins (and pins mixed with data frames) can be combined in one
#' chat: every table is materialized into a shared DuckDB connection, so the
#' LLM can join and filter across them. Pins using `engine = "sqlite"` can't
#' join multi-table chats.
#'
#' If the pin has a title, description, or tags, [QueryChat] uses them as
#' the default `data_description`, which you can override.
#'
#' @section Lazy queries with pins:
#'
#' `PinSource` materializes the full dataset into DuckDB. For large parquet
#' pins where you want lazy query execution, read the pin files yourself and
#' pass a `tbl_sql` to [querychat()] instead:
#'
#' ```r
#' paths <- pins::pin_download(board, "my_pin")
#' con <- DBI::dbConnect(duckdb::duckdb())
#' DBI::dbExecute(
#'   con,
#'   sprintf("CREATE VIEW my_pin AS SELECT * FROM read_parquet('%s')", paths[1])
#' )
#' qc <- querychat(dplyr::tbl(con, "my_pin"))
#' ```
#'
#' The pin files are still downloaded to a local cache --- `pin_download()`
#' always fetches them. But rather than loading everything into memory, DuckDB
#' reads the parquet file lazily through dbplyr.
#'
#' This approach skips the security lockdown that `PinSource` applies, so
#' LLM-generated SQL can access files on the local system.
#'
#' @examples
#' if (rlang::is_installed(c("pins", "duckdb"))) {
#'   # Create a temporary board and pin some data
#'   board <- pins::board_temp()
#'   pins::pin_write(board, mtcars, "mtcars", type = "parquet")
#'
#'   # Create a PinSource
#'   ps <- PinSource$new(board, "mtcars")
#'
#'   # Query the pinned data
#'   ps$execute_query("SELECT * FROM mtcars WHERE mpg > 25")
#'
#'   ps$cleanup()
#' }
#'
#' @export
PinSource <- R6::R6Class(
  "PinSource",
  inherit = DBISource,
  public = list(
    #' @description
    #' Create a new PinSource
    #'
    #' @param board A pins board object (e.g. from [pins::board_folder()] or
    #'   [pins::board_connect()]).
    #' @param name Name of the pin to read.
    #' @param ... Not used; included for extensibility.
    #' @param table_name Name to use for the table in SQL queries. Defaults to
    #'   the pin name.
    #' @param version Pin version to read. If `NULL` (default), reads the
    #'   latest version.
    #' @param engine Database engine to use: `"duckdb"` or `"sqlite"`. Set the
    #'   global option `querychat.DataFrameSource.engine` to specify the default
    #'   engine. If `NULL` (default), uses the first available engine from
    #'   duckdb or RSQLite (in that order). Parquet, CSV, and JSON pins are read
    #'   most efficiently with the `"duckdb"` engine; with `"sqlite"` they are
    #'   deserialized via `pin_read()` instead. JSON pins also use `pin_read()`
    #'   if DuckDB's JSON extension cannot be installed or loaded.
    #'
    #' @return A new PinSource object
    initialize = function(
      board,
      name,
      ...,
      table_name = name,
      version = NULL,
      engine = getOption("querychat.DataFrameSource.engine", NULL)
    ) {
      rlang::check_installed("pins", reason = "to use PinSource.")
      rlang::check_dots_empty()

      engine <- engine %||% get_default_dataframe_engine()
      engine <- tolower(engine)
      arg_match(engine, c("duckdb", "sqlite"))

      table_name <- sanitize_table_name(table_name)
      private$.pin_meta <- pins::pin_meta(board, name, version = version)

      # Retained so the pin can be re-materialized into a shared DuckDB
      # connection when it joins a multi-table executor (register_into()).
      private$.board <- board
      private$.name <- name
      # Snapshot the resolved version so register_into() reads the same pin
      # content even if the pin is updated after construction.
      private$.version <- private$.pin_meta$local$version %||% version
      private$.engine <- engine

      pin_type <- private$.pin_meta$type
      duckdb_file_types <- c("parquet", "csv", "json")
      use_duckdb_file_read <- engine == "duckdb" &&
        pin_type %in% duckdb_file_types

      if (use_duckdb_file_read) {
        check_installed("duckdb")
        con <- DBI::dbConnect(duckdb::duckdb())
        con_owned <- FALSE
        on.exit(if (!con_owned) DBI::dbDisconnect(con), add = TRUE)

        private$materialize_duckdb_file(con, table_name)
        duckdb_lock_down(con)
      } else {
        if (engine == "sqlite" && pin_type %in% duckdb_file_types) {
          cli::cli_warn(
            c(
              "Reading {pin_type} pin {.val {name}} into SQLite.",
              "i" = "The {.pkg duckdb} engine reads {pin_type} pins more efficiently. Install {.pkg duckdb} or pass {.code engine = \"duckdb\"} to read the pin files directly."
            )
          )
        }
        data <- pins::pin_read(board, name, version = private$.version)
        if (!is.data.frame(data)) {
          cli::cli_abort(
            "Pin {.val {name}} contains {.obj_type_friendly {data}}, not a data frame."
          )
        }
        con <- new_dataframe_connection(data, table_name, engine)
        con_owned <- FALSE
        on.exit(if (!con_owned) DBI::dbDisconnect(con), add = TRUE)
      }

      super$initialize(con, table_name)
      con_owned <- TRUE
    },

    #' @description
    #' Materialize this pin into a shared DuckDB connection.
    #'
    #' Internal hook for joining a shared `DuckDBExecutor`. The caller owns
    #' `con` and locks it down once all tables are materialized.
    #'
    #' @param con A DuckDB DBI connection, owned by the caller.
    #' @param table_name Name for the table in `con`. Defaults to the pin's
    #'   own table name.
    #'
    #' @return `NULL` (invisibly)
    register_into = function(con, table_name = self$table_name) {
      if (private$.engine != "duckdb") {
        cli::cli_abort(
          c(
            "Pin {.val {private$.name}} uses {.code engine = \"sqlite\"} and cannot join a shared DuckDB executor.",
            "i" = "Use {.code engine = \"duckdb\"} to combine pins with other tables."
          )
        )
      }
      check_installed("duckdb")

      pin_type <- private$.pin_meta$type
      tryCatch(
        {
          if (pin_type %in% c("parquet", "csv", "json")) {
            private$materialize_duckdb_file(con, table_name)
          } else {
            data <- pins::pin_read(
              private$.board,
              private$.name,
              version = private$.version
            )
            if (!is.data.frame(data)) {
              cli::cli_abort(
                "Pin {.val {private$.name}} contains {.obj_type_friendly {data}}, not a data frame."
              )
            }
            duckdb::duckdb_register(con, table_name, data, experimental = FALSE)
          }
        },
        # The snapshotted pin version may have been pruned (e.g. a
        # non-versioned board rewritten after construction); fall back to
        # this source's own copy so the shared table matches the private
        # connection. Other materialization failures still raise.
        pins_pin_version_missing = function(e) {
          duckdb::duckdb_register(
            con,
            table_name,
            self$get_data(),
            experimental = FALSE
          )
        }
      )
      invisible(NULL)
    },

    #' @description
    #' Get a human-readable description of the pin for use in the system prompt.
    #'
    #' @return A string with the pin title, description, and tags, or an empty
    #'   string if none are set.
    get_data_description = function() {
      meta <- private$.pin_meta
      parts <- character()
      if (nzchar(meta$title %||% "")) {
        parts <- c(parts, meta$title)
      }
      if (nzchar(meta$description %||% "")) {
        parts <- c(parts, meta$description)
      }
      if (length(meta$tags) > 0) {
        parts <- c(parts, paste("Tags:", paste(meta$tags, collapse = ", ")))
      }
      paste(parts, collapse = "\n\n")
    },

    #' @description
    #' Disconnect the DuckDB or SQLite connection this PinSource opened, and
    #' shut down the DuckDB instance if used.
    #'
    #' Unlike [DBISource]'s `cleanup()`, this isn't a no-op: PinSource always
    #' opens its own connection (never a caller-supplied one), so it owns it.
    #'
    #' @return `NULL` (invisibly)
    cleanup = function() {
      if (!is.null(private$.conn) && DBI::dbIsValid(private$.conn)) {
        if (inherits(private$.conn, "duckdb_connection")) {
          DBI::dbDisconnect(private$.conn, shutdown = TRUE)
        } else {
          DBI::dbDisconnect(private$.conn)
        }
      }
      invisible(NULL)
    }
  ),
  active = list(
    #' @field engine The database engine backing this pin (`"duckdb"` or
    #'   `"sqlite"`, read-only).
    engine = function() {
      private$.engine
    }
  ),
  private = list(
    has_stats = TRUE,
    .pin_meta = NULL,
    .board = NULL,
    .name = NULL,
    .version = NULL,
    .engine = NULL,
    # Materialize a parquet/CSV/JSON pin in `con` via DuckDB's native file
    # readers, falling back to R for JSON if its extension is unavailable.
    # Does not lock the connection down; the caller owns
    # `con` and decides when (or whether) to call duckdb_lock_down().
    materialize_duckdb_file = function(con, table_name) {
      pin_type <- private$.pin_meta$type
      paths <- pins::pin_download(
        private$.board,
        private$.name,
        version = private$.version
      )
      if (length(paths) != 1) {
        cli::cli_abort(
          "Pin {.val {private$.name}} contains {length(paths)} files, but PinSource requires a single-file pin (as created by {.fn pins::pin_write})."
        )
      }
      reader_fn <- switch(
        pin_type,
        parquet = "read_parquet",
        csv = "read_csv_auto",
        json = "read_json_auto"
      )
      if (pin_type == "json" && !duckdb_try_load_json(con)) {
        data <- pins::pin_read(
          private$.board,
          private$.name,
          version = private$.version
        )
        if (!is.data.frame(data)) {
          cli::cli_abort(
            "Pin {.val {private$.name}} contains {.obj_type_friendly {data}}, not a data frame."
          )
        }
        duckdb::duckdb_register(con, table_name, data, experimental = FALSE)
        return(invisible(NULL))
      }
      quoted_path <- DBI::dbQuoteLiteral(con, paths[[1]])
      sql <- sprintf(
        "CREATE TABLE %s AS SELECT * FROM %s(%s)",
        DBI::dbQuoteIdentifier(con, table_name),
        reader_fn,
        quoted_path
      )
      DBI::dbExecute(con, sql)
      invisible(NULL)
    }
  )
)
