describe("DBISource$new()", {
  it("creates proper R6 object for DBISource", {
    db <- local_sqlite_connection(new_users_df(), "users")

    db_source <- DBISource$new(db$conn, "users")
    expect_s3_class(db_source, "DBISource")
    expect_s3_class(db_source, "DataSource")
    expect_equal(db_source$table_name, "users")
  })

  it("errors with non-DBI connection", {
    expect_snapshot(error = TRUE, {
      DBISource$new(list(fake = "connection"), "test_table")
    })

    expect_snapshot(error = TRUE, {
      DBISource$new(NULL, "test_table")
    })

    expect_snapshot(error = TRUE, {
      DBISource$new("not a connection", "test_table")
    })
  })

  it("errors with invalid table_name types", {
    db <- local_sqlite_connection(new_test_df())

    expect_snapshot(error = TRUE, {
      DBISource$new(db$conn, 123)
    })

    expect_snapshot(error = TRUE, {
      DBISource$new(db$conn, c("table1", "table2"))
    })

    expect_snapshot(error = TRUE, {
      DBISource$new(db$conn, list(name = "table"))
    })
  })

  it("errors when table does not exist", {
    db <- local_sqlite_connection(new_test_df(), "existing_table")

    expect_snapshot(error = TRUE, {
      DBISource$new(db$conn, "non_existent_table")
    })
  })
})

describe("DBISource$test_query()", {
  test_df <- new_users_df()
  db <- local_sqlite_connection(test_df, "test_table")
  dbi_source <- DBISource$new(db$conn, "test_table")

  it("correctly retrieves one row of data", {
    result <- dbi_source$test_query("SELECT * FROM test_table")
    expect_s3_class(result, "data.frame")
    expect_equal(nrow(result), 1)
    expect_equal(result$id, 1)

    result <- dbi_source$test_query("SELECT * FROM test_table WHERE age > 29")
    expect_s3_class(result, "data.frame")
    expect_equal(nrow(result), 1)
    expect_equal(result$age, 30)

    result <- dbi_source$test_query(
      "SELECT * FROM test_table ORDER BY age DESC"
    )
    expect_s3_class(result, "data.frame")
    expect_equal(nrow(result), 1)
    expect_equal(result$age, 35)

    result <- dbi_source$test_query(
      "SELECT * FROM test_table WHERE age > 100"
    )
    expect_s3_class(result, "data.frame")
    expect_equal(nrow(result), 0)
  })

  it("handles errors correctly", {
    expect_error(dbi_source$test_query("SELECT * WRONG SYNTAX"))

    expect_error(dbi_source$test_query("SELECT * FROM non_existent_table"))

    expect_error(
      dbi_source$test_query(
        "SELECT non_existent_column FROM test_table"
      )
    )
  })

  it("works with different data types", {
    db <- local_sqlite_connection(new_types_df(), "types_table")
    dbi_source <- DBISource$new(db$conn, "types_table")

    result <- dbi_source$test_query("SELECT * FROM types_table")
    expect_s3_class(result, "data.frame")
    expect_equal(nrow(result), 1)
    expect_type(result$text_col, "character")
    expect_type(result$num_col, "double")
    expect_type(result$int_col, "integer")
    expect_type(result$bool_col, "integer")
  })
})

test_that("DBISource$cleanup() leaves the caller's connection open", {
  db <- local_sqlite_connection()
  source <- DBISource$new(db$conn, "test_table")

  source$cleanup()

  expect_true(DBI::dbIsValid(db$conn))
  expect_equal(nrow(source$get_data()), 5L)
})

describe("DBISource schemas", {
  it("read a single row to find column types", {
    db <- local_sqlite_connection(new_test_df())
    sent <- character()
    record <- function(sql) {
      sent <<- c(sent, sql)
      sql
    }
    classes <- column_classes_impl(db$conn, "test_table", prep_query = record)
    expect_equal(classes[["name"]], "character")
    expect_length(sent, 1)
    expect_match(sent, "LIMIT 1$")
  })

  it("find column types in databases without LIMIT", {
    db <- local_sqlite_connection(new_test_df())
    no_limit <- function(sql) sub("LIMIT 1", "NOT SUPPORTED", sql)
    classes <- column_classes_impl(db$conn, "test_table", prep_query = no_limit)
    expect_equal(classes[["name"]], "character")
  })

  it("describe the table without scanning it", {
    db <- local_sqlite_connection(new_test_df())
    source <- DBISource$new(db$conn, "test_table")
    local_mocked_bindings(
      dbGetQuery = function(...) stop("should not query"),
      .package = "DBI"
    )

    for (schema in list(
      source$get_schema(),
      source$get_schema_result()$text
    )) {
      expect_match(schema, "- id \\(INTEGER\\)")
      expect_match(schema, "- name \\(TEXT\\)")
      expect_no_match(schema, "Range:")
      expect_no_match(schema, "Categorical values:")
    }
  })

  it("include ranges and values from a data dictionary", {
    db <- local_sqlite_connection(new_test_df())
    source <- DBISource$new(db$conn, "test_table")
    schema <- source$get_schema(
      table_spec = list(
        columns = list(
          list(name = "id", range = list(1, 9)),
          list(name = "name", values = list("a", "b"))
        )
      )
    )

    expect_match(schema, "Range: 1 to 9", fixed = TRUE)
    expect_match(schema, "Categorical values: 'a', 'b'", fixed = TRUE)
  })

  it("still include ranges for data frames in either engine", {
    for (engine in c("duckdb", "sqlite")) {
      source <- local_data_frame_source(new_test_df(), engine = engine)
      expect_match(source$get_schema(), "Range: 1 to 5", fixed = TRUE)
    }
  })

  it("still include ranges for a one-row data frame among several tables", {
    skip_if_not_installed("duckdb")
    executor <- build_query_executor(list(
      one = local_data_frame_source(data.frame(id = 7L), "one"),
      two = local_data_frame_source(new_test_df(), "two")
    ))
    withr::defer(executor$cleanup())

    schema <- executor$get_schema("one", 20)
    expect_match(schema, "Range: 7 to 7", fixed = TRUE)
  })
})

describe("DBISource$fetch_rows()", {
  it("returns the first rows in order and checks the query", {
    db <- local_sqlite_connection(new_test_df())
    source <- DBISource$new(db$conn, "test_table")

    result <- source$fetch_rows("SELECT id FROM test_table ORDER BY id DESC", 2)
    expect_equal(result$id, c(5, 4))
    expect_error(source$fetch_rows("DROP TABLE test_table", 2))
  })

  it("leaves the connection usable after an error", {
    db <- local_sqlite_connection(new_test_df())
    source <- DBISource$new(db$conn, "test_table")

    expect_error(source$fetch_rows("SELECT nope FROM test_table", 2))
    expect_no_warning(DBI::dbGetQuery(db$conn, "SELECT 1"))
  })
})
