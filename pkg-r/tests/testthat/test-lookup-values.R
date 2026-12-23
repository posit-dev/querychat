new_orders_df <- function() {
  data.frame(
    `Order Name` = c(
      "50% off",
      "50 off",
      "O'Brien",
      "a_b",
      "aXb",
      NA,
      "50% off"
    ),
    n = 1:7,
    flag = TRUE,
    check.names = FALSE
  )
}

# Implements only the methods a DataSource is required to have
CustomSource <- R6::R6Class(
  "CustomSource",
  inherit = DataSource,
  private = list(conn = NULL),
  public = list(
    initialize = function(conn, table_name) {
      private$conn <- conn
      self$table_name <- table_name
    },
    execute_query = function(query) DBI::dbGetQuery(private$conn, query)
  )
)

expect_lookups <- function(lookup) {
  distinct <- c("50% off", "50 off", "O'Brien", "a_b", "aXb")
  expected <- list(
    list(NULL, distinct),
    list("  ", distinct),
    list("50%", "50% off"),
    list("A_B", "a_b"),
    list("o'b", "O'Brien"),
    list("OFF 50", c("50 off", "50% off")),
    list("zzz", character())
  )
  for (case in expected) {
    result <- lookup("Order Name", search = case[[1]], limit = 20)
    expect_equal(result$kind, "text")
    expect_length(result$values, length(case[[2]]))
    expect_setequal(result$values, case[[2]])
  }

  expect_length(lookup("Order Name", limit = 2)$values, 2)

  range <- lookup("n", limit = 20)
  expect_equal(range$kind, "range")
  expect_equal(as.numeric(unlist(range$range)), c(1, 7))

  expect_error(lookup("nope", limit = 20), "not found. Available: 'Order Name'")
}

describe("$lookup_column()", {
  it("works for data frames", {
    skip_if_no_dataframe_engine()
    source <- local_data_frame_source(new_orders_df(), "t")
    expect_lookups(source$lookup_column)
  })

  it("works for database tables", {
    db <- local_sqlite_connection(new_orders_df(), "t")
    expect_lookups(DBISource$new(db$conn, "t")$lookup_column)
  })

  it("works for lazy tables and dplyr pipelines", {
    skip_if_not_installed("dbplyr")
    skip_if_not_installed("dplyr")
    db <- local_sqlite_connection(new_orders_df(), "t")
    tbl <- dplyr::tbl(db$conn, "t")
    expect_lookups(TblSqlSource$new(tbl)$lookup_column)

    pipeline <- dplyr::filter(tbl, n > 0)
    expect_lookups(TblSqlSource$new(pipeline, "piped")$lookup_column)
  })

  it("works for multiple data frames", {
    skip_if_not_installed("duckdb")
    executor <- build_query_executor(list(
      t = local_data_frame_source(new_orders_df(), "t"),
      other = local_data_frame_source(data.frame(x = 1), "other")
    ))
    withr::defer(executor$cleanup())
    expect_lookups(function(...) executor$lookup_column("t", ...))
  })

  it("works for custom sources that don't implement it", {
    db <- local_sqlite_connection(new_orders_df(), "t")
    expect_lookups(CustomSource$new(db$conn, "t")$lookup_column)
  })

  it("leaves the connection usable after an error", {
    db <- local_sqlite_connection(new_orders_df(), "t")
    source <- DBISource$new(db$conn, "t")
    DBI::dbExecute(db$conn, "DROP TABLE t")
    expect_error(source$lookup_column("n", limit = 20))
    expect_no_warning(DBI::dbGetQuery(db$conn, "SELECT 1"))
  })
})

describe("tool_lookup_values()", {
  skip_if_no_dataframe_engine()

  lookup <- function(df, ...) {
    source <- local_data_frame_source(df, "t")
    tool <- tool_lookup_values(
      list(),
      build_query_executor(list(t = source)),
      "t"
    )
    tool("t", ...)@value
  }

  it("lists a text column's values", {
    expect_equal(lookup(data.frame(x = c("b", "c", "a")), "x"), "'a', 'b', 'c'")
  })

  it("suggests searching when there are more values", {
    df <- data.frame(x = sprintf("v%02d", 1:21))
    parts <- strsplit(lookup(df, "x"), "\n")[[1]]
    expect_length(strsplit(parts[[1]], ", ")[[1]], 20)
    expect_equal(
      parts[[2]],
      "(Only the first 20 values are shown. Use `search` to find others.)"
    )
    expect_no_match(lookup(df[1:20, , drop = FALSE], "x"), "Only the first")
  })

  it("cuts long values short", {
    result <- list(kind = "text", values = c("a", strrep("x", 5000)))
    text <- describe_column_values(result, "review", NULL)
    expect_match(text, "'a', 'xxx", fixed = TRUE)
    expect_lt(nchar(text), 250)
  })

  it("says when nothing matches", {
    expect_equal(
      lookup(data.frame(x = "a"), "x", search = "zzz"),
      "No values contain 'zzz'. Try a shorter or different search term."
    )
  })

  it("gives the range of numeric and date columns", {
    expect_equal(lookup(new_orders_df(), "n"), "Range: 1 to 7")
    dates <- data.frame(d = as.Date("2024-01-01") + 0:6)
    expect_equal(lookup(dates, "d"), "Range: 2024-01-01 to 2024-01-07")
  })

  it("says when a column has no values", {
    for (empty in list(NA_character_, NA_integer_, as.Date(NA))) {
      expect_equal(
        lookup(data.frame(x = empty), "x"),
        "Column 'x' has no values."
      )
    }
  })

  it("says when a column's type has nothing to look up", {
    expect_equal(
      lookup(new_orders_df(), "flag"),
      "Column 'flag' is BOOLEAN, so there are no values to look up."
    )
  })

  it("hides restricted values from the user", {
    source <- local_data_frame_source(new_orders_df(), "t")
    name <- list(name = "n", display = "restricted")
    data_dicts <- list(list(
      tables = list(list(name = "t", columns = list(name)))
    ))
    executor <- build_query_executor(list(t = source))
    tool <- tool_lookup_values(data_dicts, executor, "t")

    result <- tool("t", "n")
    expect_match(result@value, "do not display", fixed = TRUE)
    expect_match(result@value, "Range: 1 to 7", fixed = TRUE)
    expect_no_match(as.character(result@extra$display$html), "1 to 7")
  })

  it("rejects unknown tables", {
    source <- local_data_frame_source(new_orders_df(), "t")
    tool <- tool_lookup_values(
      list(),
      build_query_executor(list(t = source)),
      "t"
    )
    expect_error(tool("nope", "n"), "not found. Available: 't'")
  })

  it("is registered only without the query tool", {
    withr::local_envvar(OPENAI_API_KEY = "sk-dummy")
    qc <- QueryChat$new(new_orders_df(), "t")
    withr::defer(qc$cleanup())
    has_lookup <- function(tools) {
      "querychat_lookup_values" %in% names(qc$client(tools = tools)$get_tools())
    }
    expect_true(has_lookup("filter"))
    expect_false(has_lookup(c("filter", "query")))
    expect_false(has_lookup(NULL))

    skip_if_not_installed("ggsql", "0.5.2")
    expect_true(has_lookup("visualize"))
    expect_true(has_lookup(c("filter", "visualize")))
  })
})
