describe("tool_visualize_dashboard()", {
  skip_if_no_dataframe_engine()
  skip_if_not_installed("ggsql")

  it("creates a tool with correct name", {
    ds <- local_data_frame_source(new_test_df())
    session <- structure(
      list(
        output = list(),
        ns = identity
      ),
      class = "MockShinySession"
    )
    tool <- tool_visualize_dashboard(
      ds,
      session = session,
      update_fn = function(data) {}
    )
    expect_equal(tool@name, "querychat_visualize")
  })

  it("renders query fallback guidance only when query tool is enabled", {
    ds <- local_data_frame_source(new_test_df())
    session <- structure(
      list(
        output = list(),
        ns = identity
      ),
      class = "MockShinySession"
    )

    with_query <- tool_visualize_dashboard(
      ds,
      session = session,
      update_fn = function(data) {},
      has_tool_query = TRUE
    )
    without_query <- tool_visualize_dashboard(
      ds,
      session = session,
      update_fn = function(data) {},
      has_tool_query = FALSE
    )

    expect_match(
      with_query@description,
      "use `querychat_query` instead",
      fixed = TRUE
    )
    expect_no_match(
      without_query@description,
      "use `querychat_query` instead",
      fixed = TRUE
    )
    expect_no_match(
      without_query@description,
      "fall back to `querychat_query`",
      fixed = TRUE
    )
  })

  it("describes current ggsql 0.3 visualization rules", {
    ds <- local_data_frame_source(new_test_df())
    session <- structure(
      list(
        output = list(),
        ns = identity
      ),
      class = "MockShinySession"
    )
    tool <- tool_visualize_dashboard(
      ds,
      session = session,
      update_fn = function(data) {}
    )

    expect_match(
      tool@description,
      "All data transformations must happen in the `SELECT` clause.",
      fixed = TRUE
    )
    expect_match(tool@description, "DRAW range", fixed = TRUE)
    expect_no_match(
      tool@description,
      "using single quotes for strings",
      fixed = TRUE
    )
  })

  it("prints the spec and returns a simple result when session is NULL", {
    ds <- local_data_frame_source(new_test_df())

    tool <- tool_visualize_dashboard(
      ds,
      session = NULL,
      update_fn = function(data) {}
    )

    result <- tool(
      ggsql = "SELECT * FROM test_table VISUALISE value AS x DRAW histogram",
      title = "Test"
    )

    expect_match(
      result@value,
      "Chart displayed with title 'Test'.",
      fixed = TRUE
    )
    expect_equal(result@extra, list())
  })

  it("calls update_fn on success", {
    ds <- local_data_frame_source(new_test_df())
    session <- structure(
      list(
        output = list(),
        ns = identity
      ),
      class = "MockShinySession"
    )
    callback_data <- NULL
    footer_data <- NULL
    local_mocked_bindings(
      build_viz_footer = function(...) {
        footer_data <<- list(...)
        htmltools::tagList()
      },
      .package = "querychat"
    )
    tool <- tool_visualize_dashboard(
      ds,
      session = session,
      update_fn = function(data) {
        callback_data <<- data
      }
    )
    suppressWarnings(
      tool(
        ggsql = "SELECT * FROM test_table VISUALISE value AS x DRAW histogram",
        title = "Test"
      )
    )
    expect_type(callback_data, "list")
    expect_true(all(c("ggsql", "title", "widget_id") %in% names(callback_data)))
    expect_identical(footer_data$dom_widget_id, footer_data[[3]])
  })

  it("warns when PNG preview generation fails", {
    ds <- local_data_frame_source(new_test_df())
    session <- structure(
      list(
        output = list(),
        ns = identity
      ),
      class = "MockShinySession"
    )

    local_mocked_bindings(
      execute_ggsql = function(...) structure(list(), class = "ggsql_spec"),
      build_viz_footer = function(...) htmltools::tagList(),
      .package = "querychat"
    )
    local_mocked_bindings(
      ggsql_validate = function(...) {
        structure(list(valid = TRUE), class = "ggsql_validated")
      },
      ggsql_has_visual = function(...) TRUE,
      renderGgsql = function(...) shiny::renderText("ok"),
      ggsqlOutput = function(id) htmltools::div(id = id),
      ggsql_save = function(...) rlang::abort("V8 is not installed"),
      .package = "ggsql"
    )

    tool <- tool_visualize_dashboard(
      ds,
      session = session,
      update_fn = function(data) {}
    )

    expect_warning(
      result <- tool(
        ggsql = "SELECT * FROM test_table VISUALISE value AS x DRAW histogram",
        title = "Test"
      ),
      "Unable to render PNG preview",
      fixed = TRUE
    )
    expect_match(
      result@value,
      "Chart displayed with title 'Test'.",
      fixed = TRUE
    )
  })

  it("raises an error for query without VISUALISE", {
    ds <- local_data_frame_source(new_test_df())
    session <- structure(
      list(
        output = list(),
        ns = identity
      ),
      class = "MockShinySession"
    )
    tool <- tool_visualize_dashboard(
      ds,
      session = session,
      update_fn = function(data) {}
    )
    expect_error(
      tool(
        ggsql = "SELECT * FROM test_table",
        title = "No viz"
      ),
      "Query must include a VISUALISE clause"
    )
  })

  it("raises an error for bad query", {
    ds <- local_data_frame_source(new_test_df())
    session <- structure(
      list(
        output = list(),
        ns = identity
      ),
      class = "MockShinySession"
    )
    tool <- tool_visualize_dashboard(
      ds,
      session = session,
      update_fn = function(data) {}
    )
    expect_error(
      tool(
        ggsql = paste(
          "SELECT value AS x, 1 AS y FROM nonexistent_table",
          "VISUALISE x AS x, y AS y DRAW point"
        ),
        title = "Bad"
      ),
      "Catalog Error"
    )
  })

  it("uses ggsql validation errors and does not execute invalid queries", {
    ds <- local_data_frame_source(new_test_df())
    session <- structure(
      list(
        output = list(),
        ns = identity
      ),
      class = "MockShinySession"
    )
    validated <- structure(
      list(
        valid = FALSE,
        errors = data.frame(
          message = c("first ggsql error", "second ggsql error")
        )
      ),
      class = "ggsql_validated"
    )
    executed <- FALSE

    local_mocked_bindings(
      ggsql_validate = function(...) validated,
      ggsql_has_visual = function(...) TRUE,
      .package = "ggsql"
    )
    local_mocked_bindings(
      execute_ggsql = function(...) {
        executed <<- TRUE
        rlang::abort("execute_ggsql should not be called")
      },
      .package = "querychat"
    )

    tool <- tool_visualize_dashboard(
      ds,
      session = session,
      update_fn = function(data) {}
    )

    expect_error(
      tool(
        ggsql = "SELECT * FROM test_table VISUALISE value AS x DRAW point",
        title = "Bad Viz"
      ),
      "first ggsql error\nsecond ggsql error",
      fixed = TRUE
    )
    expect_false(executed)
  })

  it("reports the SQL error in a query with PLACE", {
    # ggsql_validate() wrongly blames PLACE, which would hide the real mistake
    ds <- local_data_frame_source(new_test_df())
    session <- structure(
      list(output = list(), ns = identity),
      class = "MockShinySession"
    )
    tool <- tool_visualize_dashboard(ds, session = session)
    expect_error(
      tool(
        ggsql = paste(
          "SELECT nope FROM test_table VISUALISE nope AS x",
          "DRAW histogram PLACE rule SETTING x => 3"
        ),
        title = "Bad"
      ),
      'column "nope" not found'
    )
  })

  it("rejects an invalid layer without running SQL", {
    ds <- local_data_frame_source(new_test_df())
    executed <- FALSE
    local_mocked_bindings(
      execute_ggsql = function(...) {
        executed <<- TRUE
        rlang::abort("execute_ggsql should not be called")
      },
      .package = "querychat"
    )
    session <- structure(
      list(output = list(), ns = identity),
      class = "MockShinySession"
    )
    tool <- tool_visualize_dashboard(ds, session = session)
    expect_error(
      tool(
        ggsql = "SELECT * FROM test_table VISUALISE value AS x DRAW histogram SETTING nope => 1",
        title = "Bad"
      ),
      "not 'nope'"
    )
    expect_false(executed)
  })

  it("does not fall back to stale QueryChat VISUALISE guidance for invalid ggsql", {
    ds <- local_data_frame_source(new_test_df())
    session <- structure(
      list(
        output = list(),
        ns = identity
      ),
      class = "MockShinySession"
    )
    validated <- structure(
      list(
        valid = FALSE,
        errors = data.frame(message = "upstream validation failed")
      ),
      class = "ggsql_validated"
    )

    local_mocked_bindings(
      ggsql_validate = function(...) validated,
      ggsql_has_visual = function(...) TRUE,
      .package = "ggsql"
    )

    tool <- tool_visualize_dashboard(
      ds,
      session = session,
      update_fn = function(data) {}
    )

    err <- tryCatch(
      {
        tool(
          ggsql = "SELECT * FROM test_table VISUALISE value AS x DRAW point",
          title = "Bad Viz"
        )
        NULL
      },
      error = identity
    )

    expect_s3_class(err, "error")
    expect_match(
      conditionMessage(err),
      "upstream validation failed",
      fixed = TRUE
    )
    expect_no_match(
      conditionMessage(err),
      "VISUALISE clause was not recognized",
      fixed = TRUE
    )
  })

  it("passes the namespaced DOM id into the footer", {
    ds <- local_data_frame_source(new_test_df())
    session <- structure(
      list(
        output = list(),
        ns = function(id) paste0("repro-", id)
      ),
      class = "MockShinySession"
    )
    footer_data <- NULL
    local_mocked_bindings(
      build_viz_footer = function(...) {
        footer_data <<- list(...)
        htmltools::tagList()
      },
      .package = "querychat"
    )
    tool <- tool_visualize_dashboard(
      ds,
      session = session,
      update_fn = function(data) {}
    )

    suppressWarnings(
      tool(
        ggsql = "SELECT * FROM test_table VISUALISE value AS x DRAW histogram",
        title = "Test"
      )
    )

    expect_identical(
      footer_data$dom_widget_id,
      paste0("repro-", footer_data[[3]])
    )
  })

  it("lets visualize_result() errors bubble up unchanged", {
    ds <- local_data_frame_source(new_test_df())
    long_msg <- paste(rep("word", 200), collapse = " ")
    session <- structure(
      list(
        output = list(),
        ns = identity
      ),
      class = "MockShinySession"
    )

    local_mocked_bindings(
      visualize_result = function(...) {
        rlang::abort(long_msg)
      },
      .package = "querychat"
    )

    impl <- tool_visualize_impl(
      ds,
      session = session,
      update_fn = function(data) {}
    )
    expect_error(
      impl(
        ggsql = "SELECT * FROM test_table VISUALISE value AS x DRAW histogram",
        title = "Bad"
      ),
      long_msg,
      fixed = TRUE
    )
  })
})

describe("ggsql syntax reference", {
  skip_if_no_dataframe_engine("duckdb")
  skip_if_not_installed("ggsql")

  syntax <- paste(
    readLines(system.file("prompts", "ggsql-syntax.md", package = "querychat")),
    collapse = "\n"
  )

  it("lists only real geoms", {
    table <- sub("(?s).*\\*\\*Geom types:\\*\\*", "", syntax, perl = TRUE)
    table <- sub("(?s)\n- .*", "", table, perl = TRUE)
    geoms <- gsub("`", "", regmatches(table, gregexpr("`\\w+`", table))[[1]])
    expect_contains(geoms, "point")

    is_unknown <- function(geom) {
      query <- paste("SELECT 1 AS x VISUALISE x DRAW", geom)
      errors <- ggsql::ggsql_validate(query)$errors
      any(grepl("Parse error|not recognized", errors$message))
    }
    expect_identical(Filter(is_unknown, geoms), character())
  })

  # The tables that the reference's complete examples query
  i <- 0:59
  days <- as.Date("2024-01-01") + 3 * i
  hours <- as.POSIXct("2024-01-01", tz = "UTC") + 3600 * i
  values <- as.numeric(i %% 13)
  groups <- c("A", "B", "C")[i %% 3 + 1]
  tables <- list(
    sales = data.frame(
      date = days,
      year = 2024L,
      revenue = values,
      region = groups
    ),
    orders = data.frame(order_date = days, amount = values),
    products = data.frame(category = groups),
    cars = data.frame(mpg = values, hp = rev(values), cylinders = values),
    measurements = data.frame(value = values, category = groups),
    weather = data.frame(
      day = i %% 7,
      month = groups,
      temperature = values,
      temp = values
    ),
    sensor_data = data.frame(
      date = days,
      timestamp = hours,
      temperature = values
    ),
    data = data.frame(month = hours, sales = values, region = groups),
    penguins = data.frame(bill_dep = values)
  )

  examples <- sub("(?s).*## Complete Examples", "", syntax, perl = TRUE)
  examples <- sub("(?s)## Important Notes.*", "", examples, perl = TRUE)
  pattern <- "(?s)\\*\\*([^\n]+?):\\*\\*\n```sql\n(.*?)```"
  examples <- regmatches(examples, gregexpr(pattern, examples, perl = TRUE))[[
    1
  ]]
  stopifnot(length(examples) > 0)

  for (example in examples) {
    local({
      name <- sub(pattern, "\\1", example, perl = TRUE)
      query <- sub(pattern, "\\2", example, perl = TRUE)

      it(paste("renders the complete example:", name), {
        local_mocked_bindings(
          build_viz_footer = function(...) htmltools::tagList(),
          .package = "querychat"
        )
        test_env <- environment()
        sources <- lapply(names(tables), function(table) {
          local_data_frame_source(
            tables[[table]],
            table,
            env = test_env
          )
        })
        executor <- DuckDBExecutor$new(rlang::set_names(sources, names(tables)))
        withr::defer(executor$cleanup())
        session <- structure(
          list(output = list(), ns = identity),
          class = "MockShinySession"
        )

        tool <- tool_visualize_dashboard(executor, session = session)
        expect_no_error(suppressWarnings(tool(ggsql = query, title = "")))
      })
    })
  }
})

describe("collapse_validation_errors()", {
  it("joins multiple upstream validation messages", {
    validated <- structure(
      list(
        errors = data.frame(
          message = c("first ggsql error", "second ggsql error")
        )
      ),
      class = "ggsql_validated"
    )

    expect_equal(
      collapse_validation_errors(validated),
      "first ggsql error\nsecond ggsql error"
    )
  })

  it("falls back when no validation messages are available", {
    validated <- structure(
      list(
        errors = data.frame(message = character())
      ),
      class = "ggsql_validated"
    )

    expect_equal(
      collapse_validation_errors(validated),
      "Invalid ggsql query."
    )
  })
})

describe("build_viz_footer()", {
  it("uses the Shiny Chat disclosure chevron for Show Query", {
    footer <- build_viz_footer(
      "SELECT * FROM test_table VISUALISE value AS x DRAW histogram",
      "Chart",
      "querychat_viz_raw",
      "querychat_viz_raw"
    )
    html <- as.character(footer)

    expect_match(html, "querychat-query-chevron", fixed = TRUE)
    expect_match(html, "bi-chevron-down", fixed = TRUE)
    expect_no_match(html, "\u25b6", fixed = TRUE)
  })
})

describe("visualization tool display", {
  skip_if_no_dataframe_engine()
  skip_if_not_installed("ggsql")

  it("requests Shiny Chat's framed open style", {
    ds <- local_data_frame_source(new_test_df())
    session <- structure(
      list(
        output = list(),
        ns = identity
      ),
      class = "MockShinySession"
    )

    local_mocked_bindings(
      execute_ggsql = function(...) structure(list(), class = "ggsql_spec"),
      build_viz_footer = function(...) htmltools::tagList(),
      .package = "querychat"
    )
    local_mocked_bindings(
      ggsql_validate = function(...) {
        structure(list(valid = TRUE), class = "ggsql_validated")
      },
      ggsql_has_visual = function(...) TRUE,
      renderGgsql = function(...) shiny::renderText("ok"),
      ggsqlOutput = function(id) htmltools::div(id = id),
      ggsql_save = function(...) rlang::abort("V8 is not installed"),
      .package = "ggsql"
    )

    tool <- tool_visualize_dashboard(
      ds,
      session = session,
      update_fn = function(data) {}
    )

    suppressWarnings(
      result <- tool(
        ggsql = "SELECT * FROM test_table VISUALISE value AS x DRAW histogram",
        title = "Test"
      )
    )

    expect_identical(result@extra$display$open_style, "framed")
  })
})
