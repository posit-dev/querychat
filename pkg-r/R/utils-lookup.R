# Look up one column's distinct values (text) or range (numeric and date).
#
# Returns `list(kind, sql_type, values, range)`, where `kind` is "text",
# "range", or "other". `range` is `NULL` when the column has no values.
lookup_column_impl <- function(
  conn,
  table_name,
  column,
  search = NULL,
  limit,
  prep_query = identity
) {
  lookup_column(
    column_classes_impl(conn, table_name, prep_query = prep_query),
    column,
    search = search,
    limit = limit,
    table = DBI::dbQuoteIdentifier(conn, table_name),
    quote_conn = conn,
    supports_limit = supports_limit(conn),
    fetch = function(sql, n) fetch_rows_impl(conn, prep_query(sql), n)
  )
}

# `column_classes` is a named character vector covering the whole table.
# `fetch(sql, n)` runs a query and returns at most `n` rows.
lookup_column <- function(
  column_classes,
  column,
  search,
  limit,
  table,
  quote_conn,
  supports_limit,
  fetch
) {
  if (!column %in% names(column_classes)) {
    available <- paste0("'", names(column_classes), "'", collapse = ", ")
    cli::cli_abort("Column {.val {column}} not found. Available: {available}")
  }

  col_class <- column_classes[[column]]
  col <- DBI::dbQuoteIdentifier(quote_conn, column)
  result <- list(
    kind = "other",
    sql_type = r_class_to_sql_type(col_class),
    values = character(),
    range = NULL
  )

  if (col_class %in% TEXT_CLASSES) {
    result$kind <- "text"
    sql <- paste0(
      "SELECT DISTINCT ",
      col,
      " AS value FROM ",
      table,
      " WHERE ",
      paste(
        c(
          paste(col, "IS NOT NULL"),
          search_conditions(col, search, quote_conn)
        ),
        collapse = " AND "
      ),
      " ORDER BY 1",
      if (supports_limit) paste(" LIMIT", limit)
    )
    result$values <- as.character(fetch(sql, limit)[[1]])
  } else if (col_class %in% RANGE_CLASSES) {
    result$kind <- "range"
    sql <- sprintf(
      "SELECT MIN(%s) AS min_value, MAX(%s) AS max_value FROM %s",
      col,
      col,
      table
    )
    rows <- fetch(sql, 1)
    if (nrow(rows) > 0 && !is.na(rows[[1]][[1]])) {
      result$range <- list(rows[[1]][[1]], rows[[2]][[1]])
    }
  }

  result
}

# One condition per word in `search`, each matching that word literally.
search_conditions <- function(col, search, quote_conn) {
  words <- strsplit(trimws(search %||% ""), "\\s+")[[1]]
  words <- words[nzchar(words)]
  # `!` is the escape character because backslashes need driver-specific quoting
  patterns <- paste0("%", gsub("([!%_])", "!\\1", words), "%")[seq_along(words)]
  vapply(
    patterns,
    function(pattern) {
      sprintf(
        "LOWER(%s) LIKE LOWER(%s) ESCAPE '!'",
        col,
        DBI::dbQuoteString(quote_conn, pattern)
      )
    },
    character(1),
    USE.NAMES = FALSE
  )
}

supports_limit <- function(conn) {
  dbms_name <- getElement(DBI::dbGetInfo(conn), "dbms.name") %||% ""
  !grepl("SQL Server|Oracle", dbms_name)
}
