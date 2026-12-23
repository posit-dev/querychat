local_executor <- function(df_source, env = parent.frame()) {
  executor <- build_query_executor(list(test_table = df_source))
  withr::defer(executor$cleanup(), envir = env)
  executor
}

test_that("tool_update_dashboard() checks update_fn inputs", {
  skip_if_no_dataframe_engine()

  df_source <- local_data_frame_source(new_test_df())
  executor <- local_executor(df_source)

  expect_snapshot(error = TRUE, {
    tool_update_dashboard(executor, "test_table", update_fn = NULL)
    tool_update_dashboard(
      executor,
      "test_table",
      update_fn = function(query) {}
    )
    tool_update_dashboard(
      executor,
      "test_table",
      update_fn = function(title, extra) {}
    )
  })
})

test_that("tool_reset_dashboard() checks inputs", {
  expect_snapshot(
    error = TRUE,
    tool_reset_dashboard("not_a_function", table_names = "t")
  )
})

describe("querychat_tool_starts_open()", {
  it("uses the tool default when options are unset", {
    withr::local_options(querychat.tool_details = NULL)
    withr::local_envvar(QUERYCHAT_TOOL_DETAILS = NA)

    expect_false(querychat_tool_starts_open("query"))
    expect_true(querychat_tool_starts_open("update"))
    expect_false(querychat_tool_starts_open("reset"))
  })

  it("uses the tool default when envvar is 'default'", {
    withr::local_options(querychat.tool_details = NULL)
    withr::local_envvar(QUERYCHAT_TOOL_DETAILS = "default")

    expect_false(querychat_tool_starts_open("query"))
    expect_true(querychat_tool_starts_open("update"))
    expect_false(querychat_tool_starts_open("reset"))
  })

  it("uses the tool default when option is 'default'", {
    withr::local_options(querychat.tool_details = "default")

    expect_false(querychat_tool_starts_open("query"))
    expect_true(querychat_tool_starts_open("update"))
    expect_false(querychat_tool_starts_open("reset"))
  })

  it("always expands when option is 'expanded'", {
    withr::local_options(querychat.tool_details = "expanded")

    expect_true(querychat_tool_starts_open("query"))
    expect_true(querychat_tool_starts_open("update"))
    expect_true(querychat_tool_starts_open("reset"))
  })

  it("always collapses when option is 'collapsed'", {
    withr::local_options(querychat.tool_details = "collapsed")

    expect_false(querychat_tool_starts_open("query"))
    expect_false(querychat_tool_starts_open("update"))
    expect_false(querychat_tool_starts_open("reset"))
  })
})

describe("querychat_tool_details_option()", {
  it("is case-insensitive", {
    withr::local_options(querychat.tool_details = "EXPANDED")
    expect_equal(querychat_tool_details_option(), "expanded")

    withr::local_options(querychat.tool_details = "Collapsed")
    expect_equal(querychat_tool_details_option(), "collapsed")
  })

  it("warns on invalid setting", {
    withr::local_options(querychat.tool_details = "invalid")

    expect_warning(
      querychat_tool_details_option(),
      "Invalid value for"
    )
  })

  it("gives option precedence over envvar", {
    withr::local_options(querychat.tool_details = "collapsed")
    withr::local_envvar(QUERYCHAT_TOOL_DETAILS = "expanded")

    expect_equal(querychat_tool_details_option(), "collapsed")
  })
})

describe("querychat_tool_result()", {
  skip_if_no_dataframe_engine()

  it("returns successful result for valid query action", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    result <- querychat_tool_result(
      executor,
      query = "SELECT * FROM test_table WHERE id = 1",
      action = "query"
    )

    expect_s7_class(result, ellmer::ContentToolResult)
    expect_null(result@error)

    # Value is a JSON string that round-trips to the query result
    expect_type(result@value, "character")
    value_df <- jsonlite::fromJSON(result@value)
    expect_s3_class(value_df, "data.frame")
    expect_equal(nrow(value_df), 1)
  })

  it("materializes lazy tbl results (e.g. from TblSqlSource)", {
    tbl_source <- local_tbl_sql_source()
    executor <- local_executor(tbl_source)

    result <- querychat_tool_result(
      executor,
      query = "SELECT * FROM test_table WHERE id = 1",
      action = "query"
    )

    expect_s7_class(result, ellmer::ContentToolResult)
    expect_null(result@error)
    expect_type(result@value, "character")
    expect_equal(nrow(jsonlite::fromJSON(result@value)), 1)
  })

  it("returns successful result for valid update action", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    result <- querychat_tool_result(
      executor,
      query = "SELECT * FROM test_table WHERE value > 20",
      title = "High values",
      action = "update",
      table_name = "test_table"
    )

    expect_s7_class(result, ellmer::ContentToolResult)
    expect_null(result@error)
    expect_equal(
      result@value,
      "Dashboard updated. Use `querychat_query` tool to review results, if needed."
    )
  })

  it("returns successful result for reset action", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    result <- querychat_tool_result(
      executor,
      query = NULL,
      action = "reset"
    )

    expect_s7_class(result, ellmer::ContentToolResult)
    expect_null(result@error)
    expect_equal(result@value, "The dashboard has been reset to show all data.")
  })

  it("handles query errors appropriately", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    result <- querychat_tool_result(
      executor,
      query = "SELECT * FROM nonexistent_table",
      action = "query"
    )

    expect_s7_class(result, ellmer::ContentToolResult)
    expect_s3_class(result@error, "error")
    expect_null(result@value)
  })

  it("handles update errors appropriately", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    result <- querychat_tool_result(
      executor,
      query = "INVALID SQL",
      action = "update",
      table_name = "test_table"
    )

    expect_s7_class(result, ellmer::ContentToolResult)
    expect_s3_class(result@error, "error")
    expect_null(result@value)
  })

  it("formats query results with details block", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    result <- querychat_tool_result(
      executor,
      query = "SELECT * FROM test_table LIMIT 1",
      action = "query"
    )

    markdown <- result@extra$display$markdown
    expect_match(markdown, "```sql")
    expect_match(markdown, "SELECT \\* FROM test_table LIMIT 1")
    expect_match(markdown, "<details")
    expect_match(markdown, "</details>")
  })

  it("formats update results with button HTML", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    result <- querychat_tool_result(
      executor,
      query = "SELECT * FROM test_table",
      title = "Test Filter",
      action = "update",
      table_name = "test_table"
    )

    markdown <- result@extra$display$markdown
    expect_match(markdown, "```sql")
    expect_match(markdown, "SELECT \\* FROM test_table")
    expect_match(markdown, "button")
    expect_match(markdown, "Apply Filter")
    expect_match(markdown, "data-query")
    expect_match(markdown, "data-title")
  })

  it("formats reset results with button HTML", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    result <- querychat_tool_result(
      executor,
      query = NULL,
      action = "reset"
    )

    markdown <- result@extra$display$markdown
    expect_match(markdown, "button")
    expect_match(markdown, "Reset Filter")
  })

  it("includes title in extra display metadata for update action", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    result <- querychat_tool_result(
      executor,
      query = "SELECT * FROM test_table",
      title = "Custom Title",
      action = "update",
      table_name = "test_table"
    )

    expect_equal(result@extra$display$title, "Custom Title")
  })

  it("does not include title for query action", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    result <- querychat_tool_result(
      executor,
      query = "SELECT * FROM test_table",
      title = "Should be ignored",
      action = "query"
    )

    expect_null(result@extra$display$title)
  })

  it("sets open state based on action and tool details option", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)
    withr::local_options(querychat.tool_details = NULL)

    query_result <- querychat_tool_result(
      executor,
      query = "SELECT * FROM test_table",
      action = "query"
    )
    expect_false(query_result@extra$display$open)

    reset_result <- querychat_tool_result(
      executor,
      query = NULL,
      action = "reset"
    )
    expect_false(reset_result@extra$display$open)
  })

  it("shows request on error", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    result <- querychat_tool_result(
      executor,
      query = "INVALID SQL",
      action = "query"
    )

    expect_true(result@extra$display$show_request)
  })

  it("hides request on success", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    result <- querychat_tool_result(
      executor,
      query = "SELECT * FROM test_table",
      action = "query"
    )

    expect_false(result@extra$display$show_request)
  })
})

describe("tool_query()", {
  skip_if_no_dataframe_engine()

  it("returns an ellmer tool object", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)
    tool <- tool_query(executor)

    expect_s3_class(tool, "ellmer::ToolDef")
    expect_equal(tool@name, "querychat_query")
  })

  it("includes database type in description", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)
    tool <- tool_query(executor)

    # DataFrameSource uses DuckDB
    expect_match(tool@description, "DuckDB|duckdb", ignore.case = TRUE)
  })

  it("creates a working tool function", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)
    tool <- tool_query(executor)

    # Execute the tool function
    result <- tool(query = "SELECT * FROM test_table LIMIT 1")

    expect_s7_class(result, ellmer::ContentToolResult)
    expect_null(result@error)
  })
})

describe("tool_update_dashboard()", {
  skip_if_no_dataframe_engine()

  it("returns an ellmer tool object", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    tool <- tool_update_dashboard(
      executor,
      table_names = "test_table",
      update_fn = function(query, title, table) {}
    )

    expect_s3_class(tool, "ellmer::ToolDef")
    expect_equal(tool@name, "querychat_update_dashboard")
  })

  it("includes database type in description", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    tool <- tool_update_dashboard(
      executor,
      table_names = "test_table",
      update_fn = function(query, title, table) {}
    )

    # DataFrameSource uses DuckDB
    expect_match(tool@description, "DuckDB|duckdb", ignore.case = TRUE)
  })

  it("creates a working tool function", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    res_update <- NULL
    tool <- tool_update_dashboard(
      executor,
      table_names = "test_table",
      update_fn = function(query, title, table) {
        res_update <<- list(query = query, title = title, table = table)
      }
    )

    res_tool <- tool(
      query = "SELECT * FROM test_table WHERE id > 2",
      title = "Filtered View",
      table = "test_table"
    )

    expect_s7_class(res_tool, ellmer::ContentToolResult)
    expect_equal(res_update$query, "SELECT * FROM test_table WHERE id > 2")
    expect_equal(res_update$title, "Filtered View")
    expect_equal(res_update$table, "test_table")
  })
})

describe("tool_reset_dashboard()", {
  it("returns an ellmer tool object", {
    tool <- tool_reset_dashboard(
      reset_fn = function(table) {},
      table_names = c("test_table")
    )

    expect_s3_class(tool, "ellmer::ToolDef")
    expect_equal(tool@name, "querychat_reset_dashboard")
  })

  it("uses the provided reset function", {
    reset_fn <- function(table) paste("Reset executed for", table)
    tool <- tool_reset_dashboard(reset_fn, table_names = c("test_table"))

    expect_s3_class(tool, "ellmer::ToolDef")
    expect_equal(tool("test_table"), "Reset executed for test_table")
  })
})

describe("tool_update_dashboard_impl()", {
  skip_if_no_dataframe_engine()

  it("returns a function", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    impl_fn <- tool_update_dashboard_impl(
      executor,
      table_names = "test_table",
      update_fn = function(query, title, table) {}
    )

    expect_type(impl_fn, "closure")
  })

  it("updates reactive values on successful query", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    res_update <- NULL
    impl_fn <- tool_update_dashboard_impl(
      executor,
      table_names = "test_table",
      update_fn = function(query, title, table) {
        res_update <<- list(query = query, title = title, table = table)
      }
    )

    res_tool <- impl_fn(
      query = "SELECT * FROM test_table WHERE id < 3",
      title = "First Two",
      table = "test_table"
    )

    expect_equal(res_update$query, "SELECT * FROM test_table WHERE id < 3")
    expect_equal(res_update$title, "First Two")
    expect_equal(res_update$table, "test_table")
    expect_null(res_tool@error)
  })

  it("does not update reactive values on query error", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)

    res_update <- NULL
    impl_fn <- tool_update_dashboard_impl(
      executor,
      table_names = "test_table",
      update_fn = function(query, title, table) {
        res_update <<- list(query = query, title = title, table = table)
      }
    )

    res_tool <- impl_fn(
      query = "INVALID SQL",
      title = "Should Not Update",
      table = "test_table"
    )

    # `update_fn` was not called
    expect_null(res_update)
    # because the tool resulted in an error
    expect_s3_class(res_tool@error, class = "error")
  })
})

describe("tool_get_schema()", {
  skip_if_no_dataframe_engine()

  it("renders new dict fields and hides restricted columns from the card", {
    df <- data.frame(
      id = 1:5,
      category = c("A", "B", "A", "B", "A"),
      code = c(1L, 2L, 1L, 2L, 1L),
      ssn = c("x", "y", "z", "w", "v"),
      stringsAsFactors = FALSE
    )
    df_source <- local_data_frame_source(df)
    executor <- local_executor(df_source)
    table_spec <- list(
      name = "test_table",
      constraints = list(
        list(assert = "id >= 0", description = "Non-negative id")
      ),
      columns = list(
        list(
          name = "id",
          description = "Primary key",
          label = "Identifier",
          time_zone = "UTC",
          constraints = c("positive", "required"),
          range = list(1, 5),
          examples = as.list(1:7)
        ),
        list(
          name = "category",
          values = list(A = "Alpha", B = "Beta")
        ),
        list(
          name = "code",
          values = list("1" = "Low", "2" = "High")
        ),
        list(
          name = "ssn",
          display = "restricted",
          examples = list("000-00-0000")
        )
      )
    )
    data_dicts <- list(list(tables = list(table_spec)))
    schema_result <- executor$get_schema_result(
      "test_table",
      20,
      table_spec = table_spec
    )
    text <- schema_result$text

    expect_match(text, "Label: Identifier", fixed = TRUE)
    expect_match(text, "Time zone: UTC", fixed = TRUE)
    expect_match(text, "Categorical values: 'A', 'B'", fixed = TRUE)
    expect_match(text, "Labels: A=Alpha, B=Beta", fixed = TRUE)
    # Spec values apply to numeric-coded columns too (not just text)
    expect_match(text, "Categorical values: '1', '2'", fixed = TRUE)
    expect_match(text, "Labels: 1=Low, 2=High", fixed = TRUE)
    expect_match(text, "… (2 more)", fixed = TRUE)
    expect_match(
      text,
      "[restricted: do not display in user-facing output]",
      fixed = TRUE
    )
    expect_match(text, "Table constraints:", fixed = TRUE)
    expect_match(text, "- id >= 0 (Non-negative id)", fixed = TRUE)

    # Restricted column is hidden from the user-facing card
    card_html <- as.character(schema_table(schema_result$columns))
    expect_false(grepl("ssn", card_html))
  })

  it("does not send live values of restricted columns to the LLM", {
    df <- data.frame(
      ssn = c("123-45-6789", "987-65-4321"),
      salary = c(51234, 98765),
      stringsAsFactors = FALSE
    )
    executor <- local_executor(local_data_frame_source(df))
    table_spec <- list(
      name = "test_table",
      columns = list(
        list(name = "ssn", display = "restricted"),
        list(name = "salary", display = "restricted")
      )
    )

    text <- executor$get_schema_result(
      "test_table",
      20,
      table_spec = table_spec
    )$text

    expect_match(text, "- ssn", fixed = TRUE)
    expect_no_match(text, "123-45-6789", fixed = TRUE)
    expect_no_match(text, "51234", fixed = TRUE)
  })

  it("renders spec range, value keys, and assertion constraints", {
    df <- data.frame(
      id = 1:5,
      score = 1:5,
      grp = c("A", "B", "A", "B", "A"),
      stringsAsFactors = FALSE
    )
    df_source <- local_data_frame_source(df)
    executor <- local_executor(df_source)
    table_spec <- list(
      name = "test_table",
      columns = list(
        list(name = "id", range = list(1, NULL)),
        # The spec's -.inf/.inf sentinels also mean an open bound
        list(name = "score", range = list(-Inf, 5)),
        list(
          name = "grp",
          values = list(A = "Alpha", B = "Beta"),
          constraints = list(
            list(assert = "grp <> ''", description = "Non-empty"),
            "required"
          )
        )
      )
    )
    schema_result <- executor$get_schema_result(
      "test_table",
      20,
      table_spec = table_spec
    )
    text <- schema_result$text

    # Open-ended ranges keep their known bound
    expect_match(text, "Range: 1 to ?", fixed = TRUE)
    expect_match(text, "Range: ? to 5", fixed = TRUE)
    # Map-form values keep the values (keys) as categories; labels are
    # rendered separately as a `Labels:` annotation
    expect_match(text, "Categorical values: 'A', 'B'", fixed = TRUE)
    expect_match(text, "Labels: A=Alpha, B=Beta", fixed = TRUE)
    # Assertion objects render as 'assert (description)' alongside barewords
    expect_match(text, "grp <> '' (Non-empty)", fixed = TRUE)
    expect_match(text, "required", fixed = TRUE)
  })

  it("gives the LLM everything the dictionary says about a table", {
    executor <- local_executor(local_data_frame_source(new_test_df()))
    data_dicts <- list(list(
      tables = list(list(
        name = "test_table",
        description = "One row per test.",
        details = "Test rows have id 0.",
        columns = list(
          list(name = "id", details = "Starts at 1.\nNever reused."),
          list(name = "discount")
        )
      )),
      relationships = list(
        list(
          join = "test_table.id = customers.id",
          cardinality = "many-to-one",
          description = "Who took the test.",
          conflicts = list("name")
        ),
        list(
          join = "parent.id = child.parent_id",
          aliases = list(parent = "test_table", child = "test_table")
        ),
        list(join = "my_test_table.id = customers.id")
      )
    ))
    tool <- tool_get_schema(data_dicts, executor, "test_table", 20)
    text <- tool(table_name = "test_table")@value

    expect_match(
      text,
      "Description: One row per test.\nDetails: Test rows have id 0.\nColumns:",
      fixed = TRUE
    )
    expect_match(text, "  Details: Starts at 1. Never reused.", fixed = TRUE)
    expect_match(
      text,
      "Documented in the data dictionary but not present in the table: discount.",
      fixed = TRUE
    )
    expect_match(
      text,
      paste0(
        "Relationships:\n",
        "- test_table.id = customers.id (many-to-one): Who took the test. ",
        "Same name, different meaning: name.\n",
        "- parent.id = child.parent_id: Aliases: parent=test_table, child=test_table."
      ),
      fixed = TRUE
    )
    expect_no_match(text, "my_test_table", fixed = TRUE)
  })

  it("matches dictionary columns ignoring case", {
    executor <- local_executor(local_data_frame_source(new_test_df()))
    data_dicts <- list(list(
      tables = list(list(
        name = "test_table",
        columns = list(list(name = "NAME", display = "restricted"))
      ))
    ))
    tool <- tool_get_schema(data_dicts, executor, "test_table", 20)
    text <- tool(table_name = "test_table")@value

    expect_match(text, "[restricted:", fixed = TRUE)
    expect_no_match(text, "Categorical values")
    expect_no_match(text, "not present")
  })

  it("finds values when only one column needs them", {
    df <- data.frame(region = c("east", "west"))
    executor <- local_executor(local_data_frame_source(df))
    tool <- tool_get_schema(list(), executor, "test_table", 20)
    expect_match(
      tool(table_name = "test_table")@value,
      "Categorical values: 'east', 'west'",
      fixed = TRUE
    )
  })

  it("shows the documented range of a text column", {
    executor <- local_executor(local_data_frame_source(new_test_df()))
    data_dicts <- list(list(
      tables = list(list(
        name = "test_table",
        columns = list(list(
          name = "name",
          range = list("a", NULL),
          values = list("a", "b")
        ))
      ))
    ))
    tool <- tool_get_schema(data_dicts, executor, "test_table", 20)
    expect_match(
      tool(table_name = "test_table")@value,
      "  Range: a to ?\n  Categorical values: 'a', 'b'",
      fixed = TRUE
    )
  })

  it("returns schema text with a native rich display", {
    df_source <- local_data_frame_source(new_test_df())
    executor <- local_executor(df_source)
    table_spec <- list(
      name = "test_table",
      columns = list(
        list(
          name = "id",
          description = "Primary key",
          units = "rows",
          constraints = c("positive", "required"),
          range = list(1, 5)
        )
      )
    )
    data_dicts <- list(list(tables = list(table_spec)))
    expected <- executor$get_schema_result(
      "test_table",
      20,
      table_spec = table_spec
    )
    tool <- tool_get_schema(
      data_dicts = data_dicts,
      executor = executor,
      table_names = "test_table",
      categorical_threshold = 20
    )

    result <- tool(table_name = "test_table")
    display <- result@extra$display
    html <- as.character(display$html)

    expect_equal(tool@annotations$title, "Fetch schemas")
    expect_equal(result@value, expected$text)
    expect_s3_class(display, "shinychat_tool_result_display")
    expect_equal(display$label, "test_table")
    expect_equal(display$value_preview, "3 columns")
    expect_false(display$show_request)
    expect_false(display$open)
    expect_match(html, '<div class="table-responsive">', fixed = TRUE)
    expect_match(
      html,
      '<table class="table table-sm table-hover align-middle mb-0">',
      fixed = TRUE
    )
    expect_match(html, '<thead class="table-light">', fixed = TRUE)
    expected_headers <- c(
      "Column",
      "Type",
      "Range / Values",
      "Description",
      "Constraints"
    )
    header_positions <- vapply(
      paste0('<th scope="col">', expected_headers, "</th>"),
      function(header) regexpr(header, html, fixed = TRUE)[[1]],
      integer(1)
    )
    id_cell_positions <- vapply(
      c(
        "<code>id</code>",
        "<span>INTEGER</span>",
        "<td>1 to 5</td>",
        "<td>Primary key</td>",
        "<td>positive, required</td>"
      ),
      function(content) regexpr(content, html, fixed = TRUE)[[1]],
      integer(1)
    )
    expect_true(all(header_positions > 0))
    expect_true(all(id_cell_positions > 0))
    expect_true(all(diff(header_positions) > 0))
    expect_true(all(diff(id_cell_positions) > 0))
    expect_match(
      html,
      '<th scope="row">\\s*<code>id</code>\\s*</th>'
    )
    expect_match(html, "INTEGER", fixed = TRUE)
    expect_match(html, "1 to 5", fixed = TRUE)
    expect_match(html, "'A', 'B', 'C', 'D', 'E'", fixed = TRUE)
  })

  it("uses a singular preview for one column", {
    df_source <- local_data_frame_source(data.frame(id = 1:3))
    executor <- local_executor(df_source)
    tool <- tool_get_schema(
      data_dicts = list(),
      executor = executor,
      table_names = "test_table",
      categorical_threshold = 20
    )

    result <- tool(table_name = "test_table")

    expect_equal(result@extra$display$value_preview, "1 column")
  })
})

describe("tool_update_dashboard() result messages", {
  no_rows <- paste(
    "Dashboard updated, but no rows matched. Check any text values with `%s`.",
    "If the filter is correct, tell the user there are no matches."
  )

  update <- function(executor, condition, has_tool_query) {
    updates <- 0
    tool <- tool_update_dashboard(
      executor,
      "test_table",
      update_fn = function(query, title, table) updates <<- updates + 1,
      has_tool_query = has_tool_query
    )
    expect_equal(grepl("querychat_query", tool@description), has_tool_query)
    result <- tool(
      query = paste("SELECT * FROM test_table WHERE", condition, "-- note"),
      title = "t",
      table = "test_table"
    )
    expect_null(result@error)
    expect_equal(updates, 1)
    result@value
  }

  expect_messages <- function(executor) {
    expect_equal(
      update(executor, "id = 1", TRUE),
      "Dashboard updated. Use `querychat_query` tool to review results, if needed."
    )
    expect_equal(update(executor, "id = 1", FALSE), "Dashboard updated.")
    expect_equal(
      update(executor, "id = 99", TRUE),
      sprintf(no_rows, "querychat_query")
    )
    expect_equal(
      update(executor, "id = 99", FALSE),
      sprintf(no_rows, "querychat_lookup_values")
    )
  }

  it("report whether rows matched for data frames", {
    skip_if_no_dataframe_engine()
    expect_messages(local_executor(local_data_frame_source(new_test_df())))
  })

  it("report whether rows matched for databases", {
    db <- local_sqlite_connection(new_test_df())
    expect_messages(local_executor(DBISource$new(db$conn, "test_table")))

    skip_if_not_installed("dbplyr")
    skip_if_not_installed("dplyr")
    tbl <- dplyr::tbl(db$conn, "test_table")
    expect_messages(local_executor(TblSqlSource$new(tbl)))
  })

  it("report whether rows matched for multiple data frames", {
    skip_if_not_installed("duckdb")
    executor <- build_query_executor(list(
      test_table = local_data_frame_source(new_test_df()),
      other = local_data_frame_source(new_test_df(), "other")
    ))
    withr::defer(executor$cleanup())
    expect_messages(executor)
  })
})

describe("tool_query() row cap", {
  skip_if_no_dataframe_engine()

  query_rows <- function(n) {
    source <- local_data_frame_source(data.frame(x = 1:60), "t")
    executor <- build_query_executor(list(t = source))
    expect_equal(nrow(executor$execute_query("SELECT * FROM t")), 60)
    tool_query(executor)(
      query = sprintf("SELECT x FROM t WHERE x <= %d ORDER BY x", n)
    )
  }

  it("doesn't change results of up to 50 rows", {
    expect_equal(as.character(query_rows(0)@value), "[]")

    result <- query_rows(50)
    expect_equal(jsonlite::fromJSON(result@value), data.frame(x = 1:50))
    expect_no_match(result@extra$display$markdown, "More rows matched")
  })

  it("truncates larger results and says so", {
    result <- query_rows(51)
    value <- jsonlite::fromJSON(result@value)
    expect_equal(value$rows, data.frame(x = 1:50))
    expect_equal(
      value$note,
      "Only the first 50 rows are shown, but more matched. Aggregate or filter in SQL instead of relying on these rows."
    )
    expect_match(
      result@extra$display$markdown,
      "(Showing the first 50 rows. More rows matched.)",
      fixed = TRUE
    )
  })
})
