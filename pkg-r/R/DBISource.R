#' DBI Source
#'
#' A DataSource implementation for DBI database connections (SQLite, PostgreSQL,
#' MySQL, etc.). This class wraps a DBI connection and provides SQL query
#' execution against a single table in the database.
#'
#' @examplesIf rlang::is_installed("RSQLite")
#' # Connect to a database
#' con <- DBI::dbConnect(RSQLite::SQLite(), ":memory:")
#' DBI::dbWriteTable(con, "mtcars", mtcars)
#'
#' # Create a DBI source
#' db_source <- DBISource$new(con, "mtcars")
#'
#' # Get database type
#' db_source$get_db_type()  # Returns "SQLite"
#'
#' # Execute a query
#' result <- db_source$execute_query("SELECT * FROM mtcars WHERE mpg > 25")
#'
#' # cleanup() is a no-op: you own `con`, so disconnect it yourself
#' db_source$cleanup()
#' DBI::dbDisconnect(con)
#'
#' @export
DBISource <- R6::R6Class(
  "DBISource",
  inherit = DataSource,
  private = list(
    .conn = NULL,
    # Whether schemas include ranges and values. Finding them scans the whole
    # table, so only sources whose data is already local turn this on.
    has_stats = FALSE
  ),
  public = list(
    #' @description
    #' Create a new DBISource
    #'
    #' @param conn A DBI connection object
    #' @param table_name Name of the table in the database. Can be a character
    #'   string or a [DBI::Id()] object for tables in catalogs/schemas
    #'
    #' @return A new DBISource object
    initialize = function(conn, table_name) {
      if (!inherits(conn, "DBIConnection")) {
        cli::cli_abort(
          "{.arg conn} must be a {.cls DBIConnection}, not {.obj_type_friendly {conn}}"
        )
      }

      # Validate table_name type
      if (inherits(table_name, "Id")) {
        # DBI::Id object - keep as is
      } else if (is.character(table_name) && length(table_name) == 1) {
        # Character string - keep as is
      } else {
        cli::cli_abort(
          "{.arg table_name} must be a single character string or a {.fn DBI::Id} object"
        )
      }

      # Check if table exists
      if (!DBI::dbExistsTable(conn, table_name)) {
        cli::cli_abort(
          c(
            "Table {.val {DBI::dbQuoteIdentifier(conn, table_name)}} not found in database",
            "i" = "If you're using a table in a catalog or schema, pass a {.fn DBI::Id} object to {.arg table_name}"
          )
        )
      }

      private$.conn <- conn
      self$table_name <- table_name

      # Store original column names for validation
      # Use WHERE 1=0 instead of LIMIT 0 for SQL Server compatibility
      private$colnames <- colnames(
        DBI::dbGetQuery(
          conn,
          sprintf(
            "SELECT * FROM %s WHERE 1=0",
            DBI::dbQuoteIdentifier(conn, table_name)
          )
        )
      )
    },

    #' @description Get the database type
    #' @return A string identifying the database type
    get_db_type = function() {
      # Special handling for known database types
      if (inherits(private$.conn, "duckdb_connection")) {
        return("DuckDB")
      }
      if (inherits(private$.conn, "SQLiteConnection")) {
        return("SQLite")
      }

      # Default to 'POSIX' if dbms name not found
      conn_info <- DBI::dbGetInfo(private$.conn)
      dbms_name <- getElement(conn_info, "dbms.name") %||% "POSIX"

      # Remove ' SQL', if exists (SQL is already in the prompt)
      gsub(" SQL", "", dbms_name)
    },

    #' @description
    #' Get schema information for the database table
    #'
    #' @param categorical_threshold Maximum number of unique values for a text
    #'   column to be considered categorical (default: 20). Only used by data
    #'   frame and pin sources; databases are described without scanning them.
    #' @return A string describing the schema
    get_schema = function(categorical_threshold = 20, table_spec = NULL) {
      check_number_whole(categorical_threshold, min = 1)
      get_schema_impl(
        private$.conn,
        self$table_name,
        categorical_threshold,
        table_spec = table_spec,
        stats = private$has_stats
      )
    },

    get_schema_result = function(
      categorical_threshold = 20,
      table_spec = NULL
    ) {
      check_number_whole(categorical_threshold, min = 1)
      details <- build_column_details_impl(
        private$.conn,
        self$table_name,
        categorical_threshold,
        table_spec = table_spec,
        stats = private$has_stats
      )
      list(
        text = format_schema_from_details(
          as.character(DBI::dbQuoteIdentifier(private$.conn, self$table_name)),
          details,
          table_spec = table_spec
        ),
        columns = details
      )
    },

    #' @description
    #' Get information about semantic views (if any) for the system prompt.
    #' @return A string with semantic view information, or empty string if none
    get_semantic_views_description = function() {
      if (!is_snowflake_connection(private$.conn)) {
        return("")
      }
      views <- discover_semantic_views_impl(private$.conn)
      if (length(views) == 0) {
        return("")
      }
      format_semantic_views(views)
    },

    #' @description
    #' Execute a SQL query
    #'
    #' @param query SQL query string. If NULL or empty, returns all data
    #' @return A data frame with query results
    execute_query = function(query) {
      check_string(query, allow_null = TRUE, allow_empty = TRUE)
      if (is.null(query) || !nzchar(query)) {
        query <- paste0(
          "SELECT * FROM ",
          DBI::dbQuoteIdentifier(private$.conn, self$table_name)
        )
      }

      check_query(query)
      DBI::dbGetQuery(private$.conn, query)
    },

    #' @description
    #' Test a SQL query by fetching only one row
    #'
    #' @param query SQL query string
    #' @param require_all_columns If `TRUE`, validates that the result includes
    #'   all original table columns (default: `FALSE`)
    #' @return A data frame with one row of results
    test_query = function(query, require_all_columns = FALSE) {
      check_string(query)
      check_bool(require_all_columns)
      check_query(query)

      df <- fetch_rows_impl(private$.conn, query, 1)

      if (require_all_columns) {
        result_columns <- names(df)
        missing_columns <- setdiff(private$colnames, result_columns)

        if (length(missing_columns) > 0) {
          missing_list <- paste0("'", missing_columns, "'", collapse = ", ")
          cli::cli_abort(
            c(
              "Query result missing required columns: {missing_list}",
              "i" = "The query must return all original table columns (in any order)."
            ),
            class = "querychat_missing_columns_error"
          )
        }
      }

      df
    },

    #' @description
    #' Execute a SQL query and return at most its first `n` rows
    #'
    #' @param query SQL query string
    #' @param n Maximum number of rows to return
    #' @return A data frame with at most `n` rows
    fetch_rows = function(query, n) {
      check_query(query)
      fetch_rows_impl(private$.conn, query, n)
    },

    #' @description
    #' Look up the distinct values of a text column, or the range of a numeric
    #' or date column
    #'
    #' @param column Name of the column
    #' @param search For text columns, only return values containing every word
    #'   in this string, ignoring case
    #' @param limit Maximum number of values to return
    #' @return A list with elements `kind` (`"text"`, `"range"`, or `"other"`),
    #'   `sql_type`, `values`, and `range`
    lookup_column = function(column, search = NULL, limit) {
      lookup_column_impl(
        private$.conn,
        self$table_name,
        column,
        search = search,
        limit = limit
      )
    },

    #' @description
    #' Get all data from the table
    #'
    #' @return A data frame containing all data
    get_data = function() {
      self$execute_query(NULL)
    },

    #' @description
    #' No-op: the DBI connection is owned by the caller. Disconnect it
    #' yourself with `DBI::dbDisconnect()` when your application shuts down.
    #'
    #' @return `NULL` (invisibly)
    cleanup = function() {
      invisible(NULL)
    }
  ),
  active = list(
    #' @field conn The DBI connection backing this source (read-only).
    conn = function(value) {
      if (!missing(value)) {
        cli::cli_abort("{.field conn} is read-only.")
      }
      private$.conn
    }
  )
)

# Render spec `constraints` entries (barewords and assertion objects) to text.
format_constraint_entries <- function(constraints) {
  vapply(
    constraints,
    function(c) {
      if (is.list(c)) {
        # Assertion object: {assert, language?, description?}
        txt <- c[["assert"]] %||% ""
        if (!is.null(c[["description"]])) {
          txt <- paste0(txt, " (", c[["description"]], ")")
        }
        txt
      } else {
        as.character(c)
      }
    },
    character(1)
  )
}

DEFINITIONS_HEADING <- paste0(
  "Definitions (named calculations, not columns). When a request matches one, ",
  "use its expression instead of writing your own, translated to this database's ",
  "SQL if needed. Expressions can refer to other definitions by name; replace ",
  "those names with their expressions, in parentheses:"
)

RESTRICTED_NOTE <- "[restricted: do not display in user-facing output]"

RANGE_CLASSES <- c(
  "integer",
  "integer64",
  "numeric",
  "double",
  "Date",
  "POSIXct",
  "POSIXt"
)
TEXT_CLASSES <- c("character", "factor")

# Run a query and return at most `n` rows, always releasing the result set.
fetch_rows_impl <- function(conn, query, n) {
  rs <- DBI::dbSendQuery(conn, query)
  on.exit(DBI::dbClearResult(rs), add = TRUE)
  DBI::dbFetch(rs, n = n)
}

# The R class of each column, as a named character vector. Reads one row, since
# some drivers can't report column types without one.
column_classes_impl <- function(
  conn,
  table_name,
  columns = NULL,
  prep_query = identity
) {
  # Use dbFetch(n=1) instead of LIMIT 1 for SQL Server compatibility
  sample_query <- paste0(
    "SELECT * FROM ",
    DBI::dbQuoteIdentifier(conn, table_name)
  )
  sample_data <- fetch_rows_impl(conn, prep_query(sample_query), 1)
  columns <- columns %||% names(sample_data)
  vapply(columns, function(col) class(sample_data[[col]])[1], character(1))
}

# Returns a list of named lists (one per column) with all schema metadata.
# Used by both format_schema_from_details() (LLM text) and JSON serialization (UI).
# `stats` controls whether to scan the table for ranges and values that
# `table_spec` doesn't provide; it has no default so that every caller decides.
build_column_details_impl <- function(
  conn,
  table_name,
  categorical_threshold = 20,
  columns = NULL,
  prep_query = identity,
  table_spec = NULL,
  stats
) {
  check_function(prep_query)

  documented <- list()
  for (spec in table_spec[["columns"]] %||% list()) {
    documented[[spec[["name"]]]] <- spec
  }

  columns <- columns %||% DBI::dbListFields(conn, table_name)

  select_parts <- character(0)
  numeric_columns <- character(0)
  text_columns <- character(0)

  col_classes <- column_classes_impl(conn, table_name, columns, prep_query)

  for (col in columns) {
    spec <- documented[[col]]
    col_class <- col_classes[[col]]
    # Live stats would expose real values of restricted columns to the LLM
    needs_stats <- stats && !identical(spec[["display"]], "restricted")

    if (col_class %in% RANGE_CLASSES) {
      numeric_columns <- c(numeric_columns, col)
      # Spec `range` and `values` both replace live min/max stats
      if (
        needs_stats && is.null(spec[["range"]]) && is.null(spec[["values"]])
      ) {
        select_parts <- c(
          select_parts,
          paste0(
            "MIN(",
            DBI::dbQuoteIdentifier(conn, col),
            ") as ",
            DBI::dbQuoteIdentifier(conn, paste0(col, "__min"))
          ),
          paste0(
            "MAX(",
            DBI::dbQuoteIdentifier(conn, col),
            ") as ",
            DBI::dbQuoteIdentifier(conn, paste0(col, "__max"))
          )
        )
      }
    } else if (col_class %in% TEXT_CLASSES) {
      text_columns <- c(text_columns, col)
      if (needs_stats && is.null(spec[["values"]])) {
        select_parts <- c(
          select_parts,
          paste0(
            "COUNT(DISTINCT ",
            DBI::dbQuoteIdentifier(conn, col),
            ") as ",
            DBI::dbQuoteIdentifier(conn, paste0(col, "__distinct_count"))
          )
        )
      }
    }
  }

  column_stats <- list()
  if (length(select_parts) > 0) {
    tryCatch(
      {
        stats_query <- paste0(
          "SELECT ",
          paste0(select_parts, collapse = ", "),
          " FROM ",
          DBI::dbQuoteIdentifier(conn, table_name)
        )
        result <- DBI::dbGetQuery(conn, prep_query(stats_query))
        if (nrow(result) > 0) column_stats <- as.list(result[1, ])
      },
      error = function(e) {}
    )
  }

  categorical_values <- list()
  text_cols_to_query <- character(0)
  for (col_name in text_columns) {
    if (!is.null(documented[[col_name]][["values"]])) {
      next
    }
    distinct_count_key <- paste0(col_name, "__distinct_count")
    if (
      distinct_count_key %in%
        names(column_stats) &&
        !is.na(column_stats[[distinct_count_key]]) &&
        column_stats[[distinct_count_key]] <= categorical_threshold
    ) {
      text_cols_to_query <- c(text_cols_to_query, col_name)
    }
  }
  text_cols_to_query <- unique(text_cols_to_query)
  if (length(text_cols_to_query) > 0) {
    for (col_name in text_cols_to_query) {
      tryCatch(
        {
          cat_query <- paste0(
            "SELECT DISTINCT ",
            DBI::dbQuoteIdentifier(conn, col_name),
            " FROM ",
            DBI::dbQuoteIdentifier(conn, table_name),
            " WHERE ",
            DBI::dbQuoteIdentifier(conn, col_name),
            " IS NOT NULL ORDER BY ",
            DBI::dbQuoteIdentifier(conn, col_name)
          )
          result <- DBI::dbGetQuery(conn, prep_query(cat_query))
          if (nrow(result) > 0) categorical_values[[col_name]] <- result[[1]]
        },
        error = function(e) {}
      )
    }
  }

  # Build structured column details (NA_character_ serialises to JSON null via jsonlite)
  lapply(columns, function(col) {
    spec <- documented[[col]]
    col_class <- col_classes[[col]]
    sql_type <- spec[["type"]] %||% r_class_to_sql_type(col_class)

    min_val <- NA_character_
    max_val <- NA_character_
    categories <- list()
    value_labels <- NULL
    constraints <- if (length(spec[["constraints"]]) > 0) {
      as.list(format_constraint_entries(spec[["constraints"]]))
    } else {
      list()
    }

    if (col %in% numeric_columns) {
      if (!is.null(spec[["range"]])) {
        # Spec form: two-element list [min, max]. Either end may be open:
        # null, or the spec's -.inf/.inf sentinels (which parse as -Inf/Inf).
        # (`[` indexing pads short lists with NULL instead of erroring.)
        rng <- unname(spec[["range"]])
        lo <- rng[1][[1]]
        hi <- rng[2][[1]]
        if (is.numeric(lo) && is.infinite(lo)) {
          lo <- NULL
        }
        if (is.numeric(hi) && is.infinite(hi)) {
          hi <- NULL
        }
        min_val <- as.character(lo %||% "?")
        max_val <- as.character(hi %||% "?")
        # Spec `values` replace live stats for this column (handled below),
        # so only query stats when neither `range` nor `values` is given.
      } else if (is.null(spec[["values"]])) {
        min_key <- paste0(col, "__min")
        max_key <- paste0(col, "__max")
        if (
          min_key %in%
            names(column_stats) &&
            max_key %in% names(column_stats) &&
            !is.na(column_stats[[min_key]]) &&
            !is.na(column_stats[[max_key]])
        ) {
          min_val <- as.character(column_stats[[min_key]])
          max_val <- as.character(column_stats[[max_key]])
        }
      }
    }
    # Spec `values` replace categorical inference for any column kind (a
    # numeric code can have labeled values just like a text column can).
    if (!is.null(spec[["values"]])) {
      vals <- spec[["values"]]
      # Map form (value -> label): values are the names, labels the values
      if (!is.null(names(vals))) {
        value_labels <- as.list(as.character(vals))
        names(value_labels) <- names(vals)
        vals <- as.list(names(vals))
      }
      categories <- as.list(as.character(vals))
    } else if (col %in% text_columns && col %in% names(categorical_values)) {
      vals <- categorical_values[[col]]
      if (length(vals) > 0) categories <- as.list(as.character(vals))
    }

    list(
      name = col,
      sql_type = sql_type,
      units = spec[["units"]] %||% NA_character_,
      description = spec[["description"]] %||% NA_character_,
      details = spec[["details"]] %||% NA_character_,
      label = spec[["label"]] %||% NA_character_,
      time_zone = spec[["time_zone"]] %||% NA_character_,
      display = spec[["display"]] %||% NA_character_,
      examples = if (
        !is.null(spec[["examples"]]) &&
          !identical(spec[["display"]], "restricted")
      ) {
        as.list(as.character(spec[["examples"]]))
      } else {
        list()
      },
      value_labels = value_labels,
      min_val = min_val,
      max_val = max_val,
      categories = categories,
      constraints = constraints
    )
  })
}

# Format a list of column details (from build_column_details_impl) into LLM
# schema text, along with what `table_spec` says about the table as a whole.
format_schema_from_details <- function(
  table_name_display,
  details,
  table_spec = NULL
) {
  schema_lines <- c(
    paste("Table:", table_name_display),
    if (!is.null(table_spec[["description"]])) {
      paste("Description:", table_spec[["description"]])
    },
    if (!is.null(table_spec[["details"]])) {
      paste("Details:", table_spec[["details"]])
    },
    "Columns:"
  )
  for (col in details) {
    line <- paste0("- ", col$name, " (", col$sql_type, ")")
    if (!is.na(col$units)) {
      line <- paste0(line, " [", col$units, "]")
    }
    if (!is.na(col$display) && identical(col$display, "restricted")) {
      line <- paste(
        line,
        paste0("  ", RESTRICTED_NOTE),
        sep = "\n"
      )
    }
    if (!is.na(col$label)) {
      line <- paste(line, paste0("  Label: ", col$label), sep = "\n")
    }
    if (!is.na(col$time_zone)) {
      line <- paste(line, paste0("  Time zone: ", col$time_zone), sep = "\n")
    }
    if (!is.na(col$description)) {
      line <- paste(
        line,
        paste0("  Description: ", col$description),
        sep = "\n"
      )
    }
    if (!is.na(col$details)) {
      col_details <- gsub("\\s+", " ", trimws(col$details))
      line <- paste(line, paste0("  Details: ", col_details), sep = "\n")
    }
    if (length(col$constraints) > 0) {
      line <- paste(
        line,
        paste0("  Constraints: ", paste(col$constraints, collapse = ", ")),
        sep = "\n"
      )
    }
    if (!is.na(col$min_val) && !is.na(col$max_val)) {
      line <- paste(
        line,
        paste0("  Range: ", col$min_val, " to ", col$max_val),
        sep = "\n"
      )
    } else if (length(col$categories) > 0) {
      values_str <- paste0("'", col$categories, "'", collapse = ", ")
      line <- paste(
        line,
        paste0("  Categorical values: ", values_str),
        sep = "\n"
      )
    }
    if (length(col$value_labels) > 0) {
      labels_str <- paste0(
        names(col$value_labels),
        "=",
        as.character(col$value_labels),
        collapse = ", "
      )
      line <- paste(line, paste0("  Labels: ", labels_str), sep = "\n")
    }
    if (length(col$examples) > 0) {
      shown <- col$examples[seq_len(min(5L, length(col$examples)))]
      more <- if (length(col$examples) > 5) {
        # (\u2026 is an ellipsis; R sources must stay ASCII for R CMD check)
        paste0(" \u2026 (", length(col$examples) - 5, " more)")
      } else {
        ""
      }
      line <- paste(
        line,
        paste0("  Examples: ", paste(shown, collapse = ", "), more),
        sep = "\n"
      )
    }
    schema_lines <- c(schema_lines, line)
  }

  documented <- vapply(table_spec[["columns"]], `[[`, character(1), "name")
  missing <- setdiff(documented, vapply(details, `[[`, character(1), "name"))
  sections <- c(
    paste(schema_lines, collapse = "\n"),
    if (length(missing) > 0) {
      paste0(
        "Documented in the data dictionary but not present in the table: ",
        paste(missing, collapse = ", "),
        "."
      )
    },
    bullet_section(
      "Table constraints:",
      format_constraint_entries(table_spec[["constraints"]])
    ),
    bullet_section(
      DEFINITIONS_HEADING,
      vapply(table_spec[["definitions"]], format_definition, character(1))
    ),
    bullet_section(
      "Relationships:",
      vapply(table_spec[["relationships"]], format_relationship, character(1))
    )
  )
  paste(sections, collapse = "\n\n")
}

bullet_section <- function(title, items) {
  if (length(items) > 0) {
    paste(c(title, paste("-", items)), collapse = "\n")
  }
}

format_definition <- function(definition) {
  language <- definition[["language"]]
  details <- definition[["details"]]
  head <- definition[["name"]]
  if (!is.null(language) && language %in% c("r", "python")) {
    head <- paste0(head, " (written in ", language, ")")
  }
  paste(
    c(
      paste0(head, ": ", trimws(definition[["expr"]])),
      if (!is.null(definition[["label"]])) {
        paste("  Label:", definition[["label"]])
      },
      if (!is.null(definition[["description"]])) {
        paste("  Description:", definition[["description"]])
      },
      if (!is.null(details)) {
        paste("  Details:", gsub("\\s+", " ", trimws(details)))
      }
    ),
    collapse = "\n"
  )
}

format_relationship <- function(relationship) {
  aliases <- relationship[["aliases"]]
  conflicts <- relationship[["conflicts"]]
  head <- relationship[["join"]]
  if (!is.null(relationship[["cardinality"]])) {
    head <- paste0(head, " (", relationship[["cardinality"]], ")")
  }
  notes <- c(
    relationship[["description"]],
    if (length(aliases) > 0) {
      pairs <- paste0(names(aliases), "=", unlist(aliases), collapse = ", ")
      paste0("Aliases: ", pairs, ".")
    },
    if (length(conflicts) > 0) {
      columns <- paste(unlist(conflicts), collapse = ", ")
      paste0("Same name, different meaning: ", columns, ".")
    }
  )
  if (length(notes) > 0) {
    paste0(head, ": ", paste(notes, collapse = " "))
  } else {
    head
  }
}

get_schema_impl <- function(
  conn,
  table_name,
  categorical_threshold = 20,
  columns = NULL,
  prep_query = identity,
  table_spec = NULL,
  stats
) {
  check_function(prep_query)
  details <- build_column_details_impl(
    conn,
    table_name,
    categorical_threshold,
    columns = columns,
    prep_query = prep_query,
    table_spec = table_spec,
    stats = stats
  )
  format_schema_from_details(
    as.character(DBI::dbQuoteIdentifier(conn, table_name)),
    details,
    table_spec = table_spec
  )
}

# nocov start
# Map R classes to SQL types
r_class_to_sql_type <- function(r_class) {
  switch(
    r_class,
    "integer" = "INTEGER",
    "integer64" = "INTEGER",
    "numeric" = "FLOAT",
    "double" = "FLOAT",
    "logical" = "BOOLEAN",
    "Date" = "DATE",
    "POSIXct" = "TIMESTAMP",
    "POSIXt" = "TIMESTAMP",
    "character" = "TEXT",
    "factor" = "TEXT",
    "TEXT" # default
  )
}
# nocov end

# Snowflake Semantic Views Support ----

#' Check if a connection is a Snowflake connection
#'
#' @param conn A DBI connection object
#' @return TRUE if the connection is to Snowflake
#' @noRd
is_snowflake_connection <- function(conn) {
  if (!inherits(conn, "DBIConnection")) {
    return(FALSE)
  }

  # Check for known Snowflake connection classes
  if (inherits(conn, "Snowflake")) {
    return(TRUE)
  }

  # Check dbms.name from connection info
  tryCatch(
    {
      conn_info <- DBI::dbGetInfo(conn)
      dbms_name <- tolower(conn_info[["dbms.name"]] %||% "")
      grepl("snowflake", dbms_name, ignore.case = TRUE)
    },
    error = function(e) FALSE
  )
}

#' Discover Semantic Views in Snowflake
#'
#' @param conn A DBI connection to Snowflake
#' @return A list of semantic views with name and ddl
#' @noRd
discover_semantic_views_impl <- function(conn) {
  # Check env var for early exit
  if (nzchar(Sys.getenv("QUERYCHAT_DISABLE_SEMANTIC_VIEWS", ""))) {
    return(list())
  }

  semantic_views <- list()

  # Check for semantic views in the current schema
  result <- DBI::dbGetQuery(conn, "SHOW SEMANTIC VIEWS")

  if (nrow(result) == 0) {
    cli::cli_inform(
      c("i" = "No semantic views found in current schema"),
      .frequency = "once",
      .frequency_id = "querychat_no_semantic_views"
    )
    return(list())
  }

  for (i in seq_len(nrow(result))) {
    row <- result[i, ]
    view_name <- row[["name"]]
    database_name <- row[["database_name"]]
    schema_name <- row[["schema_name"]]

    if (is.null(view_name) || is.na(view_name)) {
      next
    }

    # Build fully qualified name
    fq_name <- paste(database_name, schema_name, view_name, sep = ".")

    # Get the DDL for this semantic view
    ddl <- get_semantic_view_ddl(conn, fq_name)
    if (!is.null(ddl)) {
      semantic_views <- c(
        semantic_views,
        list(
          list(
            name = fq_name,
            ddl = ddl
          )
        )
      )
    }
  }

  semantic_views
}

#' Get the DDL for a Semantic View
#'
#' @param conn A DBI connection to Snowflake
#' @param fq_name Fully qualified name (database.schema.view_name)
#' @return The DDL text, or NULL if retrieval failed
#' @noRd
get_semantic_view_ddl <- function(conn, fq_name) {
  # Escape single quotes to prevent SQL injection
  safe_name <- gsub("'", "''", fq_name, fixed = TRUE)
  query <- sprintf("SELECT GET_DDL('SEMANTIC_VIEW', '%s')", safe_name)
  result <- DBI::dbGetQuery(conn, query)
  if (nrow(result) > 0 && ncol(result) > 0) {
    as.character(result[[1, 1]])
  } else {
    NULL
  }
}

#' Format Semantic View DDLs
#'
#' @param semantic_views A list of semantic view info (name and ddl)
#' @return A formatted string with just the DDL definitions
#' @noRd
format_semantic_view_ddls <- function(semantic_views) {
  lines <- character(0)

  for (sv in semantic_views) {
    lines <- c(
      lines,
      sprintf("### Semantic View: `%s`", sv$name),
      "",
      "```sql",
      sv$ddl,
      "```",
      ""
    )
  }

  paste(lines, collapse = "\n")
}

#' Build the complete semantic views section for the prompt
#'
#' @param semantic_views A list of semantic view info (name and ddl)
#' @return A formatted string with the full semantic views section
#' @noRd
format_semantic_views <- function(semantic_views) {
  if (length(semantic_views) == 0) {
    return("")
  }

  prompts_dir <- system.file("prompts", "semantic-views", package = "querychat")
  prompt_text <- readLines(file.path(prompts_dir, "prompt.md"), warn = FALSE)
  syntax_text <- readLines(file.path(prompts_dir, "syntax.md"), warn = FALSE)
  ddls_text <- format_semantic_view_ddls(semantic_views)

  paste(
    paste(prompt_text, collapse = "\n"),
    "",
    paste(syntax_text, collapse = "\n"),
    "",
    "<semantic_views>",
    ddls_text,
    "</semantic_views>",
    sep = "\n"
  )
}
