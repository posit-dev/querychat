describe("QueryChat$new()", {
  skip_if_no_dataframe_engine()

  it("automatically converts data.frame to DataFrameSource", {
    qc <- QueryChat$new(
      data_source = new_test_df(),
      table_name = "test_df",
      greeting = "Test greeting"
    )
    withr::defer(qc$cleanup())

    expect_s3_class(qc_data_source(qc, "test_df"), "DataSource")
    expect_s3_class(qc_data_source(qc, "test_df"), "DataFrameSource")
  })

  it("accepts DataFrameSource directly", {
    df_source <- local_data_frame_source(new_test_df(), "test_source")

    qc <- QueryChat$new(
      data_source = df_source,
      table_name = "test_source",
      greeting = "Test greeting"
    )

    expect_s3_class(qc_data_source(qc, "test_source"), "DataFrameSource")
    expect_equal(qc_data_source(qc, "test_source")$table_name, "test_source")
  })

  it("accepts DBISource", {
    db <- local_sqlite_connection(new_test_df())
    dbi_source <- DBISource$new(db$conn, "test_table")

    qc <- QueryChat$new(
      data_source = dbi_source,
      table_name = "test_table",
      greeting = "Test greeting"
    )

    expect_s3_class(qc_data_source(qc, "test_table"), "DBISource")
    expect_equal(qc_data_source(qc, "test_table")$table_name, "test_table")
  })

  it("infers table_name from data.frame variable name", {
    my_data <- new_test_df()
    qc <- QueryChat$new(my_data, greeting = "Test")
    withr::defer(qc$cleanup())

    expect_equal(qc_data_source(qc, "my_data")$table_name, "my_data")
    expect_equal(qc$id, "querychat_my_data")
  })

  it("loads greeting from file if file exists", {
    withr::local_envvar(OPENAI_API_KEY = "boop")

    greeting_file <- withr::local_tempfile(fileext = ".md")
    greeting_text <- "# Welcome to the data!"
    writeLines(greeting_text, greeting_file)

    qc <- QueryChat$new(
      new_test_df(),
      table_name = "test_df",
      greeting = greeting_file
    )
    withr::defer(qc$cleanup())

    # File content should be loaded (exact format depends on read_utf8 implementation)
    expect_type(qc$greeting, "character")
    expect_match(qc$greeting, greeting_text, fixed = TRUE)
  })

  it("uses greeting string directly if file doesn't exist", {
    qc <- QueryChat$new(
      new_test_df(),
      table_name = "test_df",
      greeting = "Simple greeting"
    )
    withr::defer(qc$cleanup())
    expect_match(qc$greeting, "Simple greeting", fixed = TRUE)
  })

  it("errors with invalid argument types", {
    expect_snapshot(error = TRUE, {
      QueryChat$new(test_df, table_name = "test", id = 123)
    })

    expect_snapshot(error = TRUE, {
      QueryChat$new(test_df, table_name = "test", greeting = 123)
    })

    expect_snapshot(error = TRUE, {
      QueryChat$new(
        test_df,
        table_name = "test",
        categorical_threshold = "not_a_number"
      )
    })

    expect_snapshot(error = TRUE, {
      QueryChat$new(test_df, table_name = "test", cleanup = "not_logical")
    })
  })
})

describe("QueryChat deferred client", {
  it("accepts NULL data_source with table_name", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    expect_equal(length(qc$table_names()), 0L)
    expect_equal(qc$id, "querychat_users")
  })

  it("does not require table_name when data_source is NULL", {
    qc <- QueryChat$new(NULL, greeting = "Test")
    expect_equal(qc$id, "querychat")
    expect_equal(length(qc$table_names()), 0L)
  })

  it("explicit table_name = NULL is treated the same as omitting it", {
    qc <- QueryChat$new(NULL, table_name = NULL, greeting = "Test")
    expect_equal(qc$id, "querychat")
  })

  it("stores client spec without resolving it", {
    withr::local_envvar(OPENAI_API_KEY = NA)
    withr::local_options(querychat.client = NULL)
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    expect_equal(length(qc$table_names()), 0L)
  })

  it("stores explicit client string as spec", {
    withr::local_envvar(OPENAI_API_KEY = "boop")
    qc <- QueryChat$new(NULL, "users", greeting = "Test", client = "openai")
    expect_equal(length(qc$table_names()), 0L)
  })

  it("$client() errors when data_source is NULL", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    expect_error(
      qc$client(),
      "data_source.*must be set|data_source.*set before"
    )
  })

  it("$console() errors when data_source is NULL", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    expect_error(
      qc$console(),
      "data_source.*must be set|data_source.*set before"
    )
  })

  it("$generate_greeting() errors when data_source is NULL", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    expect_error(
      qc$generate_greeting(),
      "data_source.*must be set|data_source.*set before"
    )
  })

  it("$system_prompt errors when data_source is NULL", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    expect_error(
      qc$system_prompt,
      "data_source.*must be set|data_source.*set before"
    )
  })

  it("works after adding table via add_table()", {
    skip_if_no_dataframe_engine()
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    qc$add_table(new_users_df(), "users")

    expect_s3_class(qc_data_source(qc, "users"), "DataFrameSource")
    prompt <- qc$system_prompt
    expect_match(prompt, "users")
  })
})

describe("QueryChat integration with DBISource", {
  it("works with iris dataset queries", {
    skip_if_not_installed("RSQLite")

    library(DBI)
    library(RSQLite)

    temp_db <- withr::local_tempfile(fileext = ".db")
    conn <- dbConnect(RSQLite::SQLite(), temp_db)
    dbWriteTable(conn, "iris", iris, overwrite = TRUE)
    dbDisconnect(conn)

    db_conn <- dbConnect(RSQLite::SQLite(), temp_db)
    withr::defer(dbDisconnect(db_conn))

    iris_source <- DBISource$new(db_conn, "iris")

    withr::local_envvar(OPENAI_API_KEY = "boop")
    mock_client <- ellmer::chat_openai()

    qc <- QueryChat$new(
      data_source = iris_source,
      table_name = "iris",
      greeting = "Test greeting",
      client = mock_client
    )

    iris_source <- qc_data_source(qc, "iris")
    expect_s3_class(iris_source, "DBISource")
    expect_s3_class(iris_source, "DataSource")

    result_data <- iris_source$execute_query(NULL)
    expect_s3_class(result_data, "data.frame")
    expect_equal(nrow(result_data), 150)
    expect_equal(ncol(result_data), 5)

    query_result <- iris_source$execute_query(
      "SELECT \"Sepal.Length\", \"Sepal.Width\" FROM iris WHERE \"Species\" = 'setosa'"
    )
    expect_s3_class(query_result, "data.frame")
    expect_equal(nrow(query_result), 50)
    expect_equal(ncol(query_result), 2)
    expect_true(all(c("Sepal.Length", "Sepal.Width") %in% names(query_result)))
  })
})

describe("QueryChat$cleanup()", {
  skip_if_no_dataframe_engine()

  it("cleans up data source resources", {
    test_df <- new_test_df()
    qc <- QueryChat$new(test_df, greeting = "Test")

    # Cleanup should not error
    expect_silent(qc$cleanup())

    # Should be idempotent
    expect_silent(qc$cleanup())
  })
})

describe("QueryChat$system_prompt", {
  skip_if_no_dataframe_engine()

  it("returns the system prompt from the client", {
    test_df <- new_test_df()
    qc <- QueryChat$new(test_df, greeting = "Test")
    withr::defer(qc$cleanup())

    prompt <- qc$system_prompt

    expect_type(prompt, "character")
    expect_true(nchar(prompt) > 0)
    # Should contain table name
    expect_true(grepl("test_df", prompt, fixed = TRUE))
  })

  it("doesn't include update instructions if not enabled", {
    template <- "{{#has_tool_update}}update tool enabled!{{/has_tool_update}}"

    qc <- QueryChat$new(
      new_test_df(),
      "test_df",
      tools = "query",
      prompt_template = template
    )
    withr::defer(qc$cleanup())

    expect_equal(qc$system_prompt, "")
  })

  it("doesn't include query instructions if not enabled", {
    template <- "{{#has_tool_query}}query tool enabled!{{/has_tool_query}}"

    qc <- QueryChat$new(
      new_test_df(),
      "test_df",
      tools = "update",
      prompt_template = template
    )
    withr::defer(qc$cleanup())

    expect_equal(qc$system_prompt, "")
  })

  it("doesn't include update instructions if not enabled (full prompt)", {
    qc <- QueryChat$new(
      new_test_df(),
      "test_df",
      tools = "query"
    )
    withr::defer(qc$cleanup())

    tool_header <- "Filtering and Sorting Data"

    expect_no_match(qc$system_prompt, tool_header)
    expect_no_match(qc$client()$get_system_prompt(), tool_header)
    expect_match(qc$client(tools = "update")$get_system_prompt(), tool_header)
  })

  it("doesn't include query instructions if not enabled (full prompt)", {
    qc <- QueryChat$new(
      new_test_df(),
      "test_df",
      tools = "update"
    )
    withr::defer(qc$cleanup())

    tool_header <- "Answering Questions About Data"

    expect_no_match(qc$system_prompt, tool_header)
    expect_no_match(qc$client()$get_system_prompt(), tool_header)
    expect_match(qc$client(tools = "query")$get_system_prompt(), tool_header)
  })
})

describe("QueryChat$data_source", {
  skip_if_no_dataframe_engine()

  it("errors when accessed (removed)", {
    test_df <- new_test_df()
    qc <- QueryChat$new(test_df, greeting = "Test")
    withr::defer(qc$cleanup())

    expect_error(qc$data_source, "removed")
  })

  it("errors when set (removed)", {
    test_df <- new_test_df()
    qc <- QueryChat$new(test_df, greeting = "Test")
    withr::defer(qc$cleanup())

    expect_error(qc$data_source <- test_df, "removed")
  })
})

describe("QueryChat$client()", {
  skip_if_no_dataframe_engine()

  it("uses default tools when tools = NA", {
    qc <- QueryChat$new(
      new_test_df(),
      "test_df",
      tools = c("update", "query")
    )
    withr::defer(qc$cleanup())

    client <- qc$client(tools = NA)

    # Should have both update and query tools
    tool_names <- sapply(client$get_tools(), function(t) t@name)
    expect_contains(tool_names, "querychat_update_dashboard")
    expect_contains(tool_names, "querychat_reset_dashboard")
    expect_contains(tool_names, "querychat_query")
  })

  it("overrides default tools when tools parameter is provided", {
    qc <- QueryChat$new(
      new_test_df(),
      "test_df",
      tools = c("update", "query")
    )
    withr::defer(qc$cleanup())

    client <- qc$client(tools = "query")

    # Should only have query tool (plus get_schema)
    tool_names <- sapply(client$get_tools(), function(t) t@name)
    expect_contains(tool_names, "querychat_query")
    expect_false("querychat_update_dashboard" %in% tool_names)
    expect_false("querychat_reset_dashboard" %in% tool_names)
  })

  it("registers only update tools when tools = 'update'", {
    qc <- QueryChat$new(
      new_test_df(),
      "test_df"
    )
    withr::defer(qc$cleanup())

    client <- qc$client(tools = "update")

    tool_names <- sapply(client$get_tools(), function(t) t@name)
    expect_contains(tool_names, "querychat_update_dashboard")
    expect_contains(tool_names, "querychat_reset_dashboard")
    expect_false("querychat_query" %in% tool_names)
  })

  it("treats 'filter' as an alias for 'update'", {
    qc <- QueryChat$new(
      new_test_df(),
      "test_df"
    )
    withr::defer(qc$cleanup())

    client <- qc$client(tools = "filter")

    tool_names <- sapply(client$get_tools(), function(t) t@name)
    expect_contains(tool_names, "querychat_update_dashboard")
    expect_contains(tool_names, "querychat_reset_dashboard")
    expect_false("querychat_query" %in% tool_names)
  })

  it("normalizes c('filter', 'query') to update + query tools", {
    qc <- QueryChat$new(
      new_test_df(),
      "test_df",
      tools = c("filter", "query")
    )
    withr::defer(qc$cleanup())

    client <- qc$client(tools = NA)

    tool_names <- sapply(client$get_tools(), function(t) t@name)
    expect_contains(tool_names, "querychat_update_dashboard")
    expect_contains(tool_names, "querychat_reset_dashboard")
    expect_contains(tool_names, "querychat_query")
  })

  it("deduplicates when both 'filter' and 'update' are provided", {
    qc <- QueryChat$new(
      new_test_df(),
      "test_df",
      tools = c("filter", "update", "query")
    )
    withr::defer(qc$cleanup())

    expect_equal(qc$tools, c("update", "query"))
  })

  it("registers only query tool when tools = 'query'", {
    qc <- QueryChat$new(
      new_test_df(),
      "test_df"
    )
    withr::defer(qc$cleanup())

    client <- qc$client(tools = "query")

    tool_names <- sapply(client$get_tools(), function(t) t@name)
    expect_contains(tool_names, "querychat_query")
    expect_false("querychat_update_dashboard" %in% tool_names)
    expect_false("querychat_reset_dashboard" %in% tool_names)
  })

  it("registers visualize tool when tools include 'visualize'", {
    skip_if_not_installed("ggsql", "0.5.2")
    session <- structure(
      list(
        output = list(),
        ns = identity
      ),
      class = "MockShinySession"
    )

    qc <- QueryChat$new(
      new_test_df(),
      "test_df",
      tools = c("query", "visualize")
    )
    withr::defer(qc$cleanup())

    client <- qc$client(tools = c("query", "visualize"), session = session)

    tool_names <- sapply(client$get_tools(), function(t) t@name)
    expect_contains(tool_names, "querychat_query")
    expect_contains(tool_names, "querychat_visualize")
    expect_false("querychat_update_dashboard" %in% tool_names)
    expect_false("querychat_reset_dashboard" %in% tool_names)
  })

  it("registers visualize tool without a session", {
    skip_if_not_installed("ggsql", "0.5.2")

    qc <- QueryChat$new(
      new_test_df(),
      "test_df"
    )
    withr::defer(qc$cleanup())

    client <- qc$client(tools = "visualize")

    tool_names <- sapply(client$get_tools(), function(t) t@name)
    expect_contains(tool_names, "querychat_visualize")
  })

  it("registers only visualize tool when tools = 'visualize'", {
    skip_if_not_installed("ggsql", "0.5.2")
    session <- structure(
      list(
        output = list(),
        ns = identity
      ),
      class = "MockShinySession"
    )

    qc <- QueryChat$new(
      new_test_df(),
      "test_df"
    )
    withr::defer(qc$cleanup())

    client <- qc$client(tools = "visualize", session = session)

    tool_names <- sapply(client$get_tools(), function(t) t@name)
    # get_schema is always registered when tools != NULL
    expect_contains(tool_names, "querychat_visualize")
    expect_false("querychat_update_dashboard" %in% tool_names)
    expect_false("querychat_reset_dashboard" %in% tool_names)
    expect_false("querychat_query" %in% tool_names)
  })

  it("drops the visualize tool with a warning when ggsql is missing", {
    # Earlier tests may have already emitted this once-per-session warning.
    withr::local_options(rlib_warning_verbosity = "verbose")
    local_mocked_bindings(
      is_installed = function(...) FALSE,
      .package = "rlang"
    )

    expect_warning(
      tools <- check_viz_deps(c("update", "query", "visualize")),
      "ggsql"
    )
    expect_equal(tools, c("update", "query"))

    # Non-viz tool sets pass through untouched
    expect_equal(check_viz_deps(c("update", "query")), c("update", "query"))
    expect_null(check_viz_deps(NULL))
  })

  it("errors when the visualize tool is explicitly requested with ggsql too old", {
    local_mocked_bindings(
      check_installed = function(pkg, ..., version = NULL) {
        rlang::abort(sprintf("%s >= %s is required", pkg, version))
      },
      .package = "rlang"
    )

    # Explicit tools in $new() are a hard version check
    expect_error(
      QueryChat$new(new_test_df(), "test_df", tools = c("query", "visualize")),
      "ggsql >= 0.5.2 is required"
    )
  })

  it("errors when $client() explicitly requests the visualize tool with ggsql too old", {
    qc <- QueryChat$new(new_test_df(), "test_df")
    withr::defer(qc$cleanup())

    local_mocked_bindings(
      check_installed = function(pkg, ..., version = NULL) {
        rlang::abort(sprintf("%s >= %s is required", pkg, version))
      },
      .package = "rlang"
    )

    expect_error(
      qc$client(tools = c("query", "visualize")),
      "ggsql >= 0.5.2 is required"
    )
  })

  it("drops the visualize tool from $new() without error when tools are defaulted and ggsql is too old", {
    withr::local_options(rlib_warning_verbosity = "verbose")
    real_is_installed <- get("is_installed", asNamespace("rlang"))
    local_mocked_bindings(
      is_installed = function(pkg, ..., version = NULL) {
        if (identical(pkg, "ggsql")) {
          FALSE
        } else {
          real_is_installed(pkg, version = version)
        }
      },
      .package = "rlang"
    )

    expect_warning(
      qc <- QueryChat$new(new_test_df(), "test_df"),
      "ggsql"
    )
    withr::defer(qc$cleanup())

    expect_false("visualize" %in% qc$tools)
    client <- qc$client()
    tool_names <- sapply(client$get_tools(), function(t) t@name)
    expect_false("querychat_visualize" %in% tool_names)
  })

  it("registers the visualize tool when the explicit dependency check passes", {
    # Runs regardless of the installed ggsql version: the version gate is
    # mocked, so this exercises registration, not the version check.
    local_mocked_bindings(
      check_installed = function(pkg, ..., version = NULL) invisible(TRUE),
      .package = "rlang"
    )

    session <- structure(
      list(
        output = list(),
        ns = identity
      ),
      class = "MockShinySession"
    )

    qc <- QueryChat$new(
      new_test_df(),
      "test_df",
      tools = c("query", "visualize")
    )
    withr::defer(qc$cleanup())

    client <- qc$client(tools = c("query", "visualize"), session = session)
    tool_names <- sapply(client$get_tools(), function(t) t@name)
    expect_contains(tool_names, "querychat_visualize")
  })

  it("returns client with no tools when tools = NULL", {
    qc <- QueryChat$new(
      new_test_df(),
      "test_df"
    )
    withr::defer(qc$cleanup())

    client <- qc$client(tools = NULL)

    expect_length(client$get_tools(), 0)
  })

  it("sets system prompt based on tools parameter", {
    qc <- QueryChat$new(
      new_test_df(),
      "test_df"
    )
    withr::defer(qc$cleanup())

    client_query <- qc$client(tools = "query")
    client_update <- qc$client(tools = "update")

    prompt_query <- client_query$get_system_prompt()
    prompt_update <- client_update$get_system_prompt()

    # Query client should have query instructions but not update
    expect_match(prompt_query, "Answering Questions About Data")
    expect_no_match(prompt_query, "Filtering and Sorting Data")

    # Update client should have update instructions but not query
    expect_match(prompt_update, "Filtering and Sorting Data")
    expect_no_match(prompt_update, "Answering Questions About Data")
  })

  it("passes update_dashboard callback to tool", {
    qc <- QueryChat$new(
      new_test_df(),
      "test_df"
    )
    withr::defer(qc$cleanup())

    update_calls <- list()
    client <- qc$client(
      tools = "update",
      update_dashboard = function(query, title, table) {
        update_calls <<- list(query = query, title = title, table = table)
      }
    )

    # Find and call the update tool
    tools <- client$get_tools()
    update_tool <- tools[[
      which(
        sapply(tools, function(t) {
          t@name == "querychat_update_dashboard"
        })
      )
    ]]

    # Call the tool - it should execute the query and call the callback
    result <- update_tool(
      query = "SELECT * FROM test_df WHERE id = 1",
      title = "Test Filter",
      table = "test_df"
    )

    expect_null(result@error)
    expect_equal(update_calls$query, "SELECT * FROM test_df WHERE id = 1")
    expect_equal(update_calls$title, "Test Filter")
    expect_equal(update_calls$table, "test_df")
  })

  it("passes reset_dashboard callback to tool", {
    qc <- QueryChat$new(
      new_test_df(),
      "test_df"
    )
    withr::defer(qc$cleanup())

    reset_called_with <- NULL
    client <- qc$client(
      tools = "update",
      reset_dashboard = function(table) {
        reset_called_with <<- table
      }
    )

    # Find and call the reset tool
    tools <- client$get_tools()
    reset_tool <- tools[[
      which(
        sapply(tools, function(t) {
          t@name == "querychat_reset_dashboard"
        })
      )
    ]]

    # Call the tool
    reset_tool("test_df")

    expect_equal(reset_called_with, "test_df")
  })

  it("returns independent client instances on each call", {
    qc <- QueryChat$new(
      new_test_df(),
      "test_df"
    )
    withr::defer(qc$cleanup())

    client1 <- qc$client()
    client2 <- qc$client()

    # Should be different objects
    expect_false(identical(client1, client2))

    # Modifying one shouldn't affect the other
    client1$set_turns(list(ellmer::Turn("user", "test message")))
    expect_length(client1$get_turns(), 1)
    expect_length(client2$get_turns(), 0)
  })

  it("returns independent instances when client spec is a Chat object", {
    withr::local_envvar(OPENAI_API_KEY = "boop")
    chat_spec <- ellmer::chat_openai()

    qc <- QueryChat$new(
      new_test_df(),
      "test_df",
      client = chat_spec
    )
    withr::defer(qc$cleanup())

    client1 <- qc$client()
    client2 <- qc$client()

    expect_false(identical(client1, client2))

    client1$set_turns(list(ellmer::Turn("user", "test message")))
    expect_length(client1$get_turns(), 1)
    expect_length(client2$get_turns(), 0)
  })

  it("respects QueryChat initialization tools by default", {
    qc_query_only <- QueryChat$new(
      new_test_df(),
      "test_df",
      tools = "query"
    )
    withr::defer(qc_query_only$cleanup())

    client <- qc_query_only$client()
    tool_names <- sapply(client$get_tools(), function(t) t@name)

    expect_contains(tool_names, "querychat_query")
    expect_false("querychat_update_dashboard" %in% tool_names)
  })
})

test_that("QueryChat$generate_greeting() generates a greeting using the LLM client", {
  skip_if_no_dataframe_engine()

  client <- mock_ellmer_chat_client(
    public = list(
      chat = function(message, ...) {
        expect_equal(message, GREETING_PROMPT)
        "Welcome! This is a mock response for testing."
      }
    )
  )

  test_df <- new_test_df()

  # Create a mock client that returns a fixed greeting
  qc <- QueryChat$new(test_df, client = client)
  withr::defer(qc$cleanup())

  greeting <- qc$generate_greeting()
  expect_equal(greeting, "Welcome! This is a mock response for testing.")
})

test_that("QueryChat$server() errors when called outside Shiny context", {
  skip_if_no_dataframe_engine()
  withr::local_envvar(OPENAI_API_KEY = "boop")

  test_df <- new_test_df()
  qc <- QueryChat$new(test_df, greeting = "Test")
  withr::defer(qc$cleanup())

  expect_snapshot(error = TRUE, {
    qc$server()
  })
})

test_that("QueryChat$new() validates history and stores it verbatim", {
  skip_if_no_dataframe_engine()

  test_df <- new_test_df()

  qc_default <- QueryChat$new(test_df, greeting = "Test")
  withr::defer(qc_default$cleanup())
  expect_null(qc_default$history)

  qc_false <- QueryChat$new(
    test_df,
    table_name = "test_df2",
    greeting = "Test",
    history = FALSE
  )
  withr::defer(qc_false$cleanup())
  expect_false(qc_false$history)

  expect_error(
    QueryChat$new(
      test_df,
      table_name = "test_df3",
      greeting = "Test",
      history = "nope"
    ),
    class = "rlang_error"
  )
})

test_that("QueryChat$server() resolves history (explicit > constructor > TRUE) and warns on enable_bookmarking", {
  skip_if_no_dataframe_engine()
  withr::local_envvar(OPENAI_API_KEY = "boop")

  captured <- NULL
  local_mocked_bindings(
    mod_server = function(id, ..., history) {
      captured <<- history
      list()
    },
    .package = "querychat"
  )

  qc <- local_querychat(history = FALSE)

  expect_no_warning(
    shiny::testServer(
      function(input, output, session) qc$server(),
      {
        expect_false(captured)
      }
    ),
    class = "lifecycle_warning_deprecated"
  )

  shiny::testServer(
    function(input, output, session) qc$server(history = TRUE),
    {
      expect_true(captured)
    }
  )

  qc_no_history <- local_querychat(client = mock_ellmer_chat_client())
  shiny::testServer(
    function(input, output, session) qc_no_history$server(),
    {
      expect_true(captured)
    }
  )

  expect_snapshot(
    shiny::testServer(
      function(input, output, session) {
        qc_no_history$server(enable_bookmarking = TRUE)
      },
      {
        expect_s3_class(captured, "chat_history_config")
        expect_equal(captured$restore_mode, "bookmark")
      }
    )
  )

  # `history` (explicit or from the constructor) always wins over
  # `enable_bookmarking`, which only fills in when neither was set.
  suppressWarnings(
    shiny::testServer(
      function(input, output, session) {
        qc_no_history$server(history = FALSE, enable_bookmarking = TRUE)
      },
      {
        expect_false(captured)
      }
    )
  )

  suppressWarnings(
    shiny::testServer(
      function(input, output, session) qc$server(enable_bookmarking = TRUE),
      {
        expect_false(captured)
      }
    )
  )
})

test_that("QueryChat$app_obj() infers Shiny bookmarking from history's restore_mode", {
  skip_if_no_dataframe_engine()
  withr::local_envvar(OPENAI_API_KEY = "boop")

  qc_default <- local_querychat()
  app_default <- qc_default$app_obj()
  expect_equal(app_default$appOptions$bookmarkStore, "server")

  qc_browser <- local_querychat(history = TRUE)
  app_browser <- qc_browser$app_obj()
  expect_equal(app_browser$appOptions$bookmarkStore, "disable")

  qc_explicit_off <- local_querychat(history = FALSE)
  app_explicit_off <- qc_explicit_off$app_obj()
  expect_equal(app_explicit_off$appOptions$bookmarkStore, "disable")

  qc_no_history <- local_querychat()
  app_call_override <- qc_no_history$app_obj(
    history = shinychat::history_options(restore_mode = "bookmark")
  )
  expect_equal(app_call_override$appOptions$bookmarkStore, "server")
})

describe("QueryChat internal client handoff availability", {
  skip_if_no_dataframe_engine()

  local_mocked_r6_class(
    QueryChat,
    public = list(
      internal_client = function(handoff_available = FALSE) {
        private$create_session_client(
          table_set = private$.table_set,
          tools = NULL,
          handoff_available = handoff_available
        )
      }
    )
  )

  it("keeps public clients unavailable while allowing internal opt-in", {
    qc <- QueryChat$new(new_test_df(), "test_df")
    withr::defer(qc$cleanup())

    public_client <- qc$client(tools = NULL)
    handoff_client <- qc$internal_client(handoff_available = TRUE)

    expect_no_match(
      public_client$get_system_prompt(),
      "/handoff",
      fixed = TRUE
    )
    expect_match(
      handoff_client$get_system_prompt(),
      "/handoff",
      fixed = TRUE
    )
    expect_length(handoff_client$get_tools(), 0L)
  })
})

describe("querychat()", {
  skip_if_no_dataframe_engine()
  withr::local_envvar(OPENAI_API_KEY = "boop")

  it("creates a QueryChat object", {
    test_df <- new_test_df()
    qc <- querychat(test_df, greeting = "Test greeting")
    withr::defer(qc$cleanup())

    expect_s3_class(qc, "QueryChat")
    expect_s3_class(qc_data_source(qc, "test_df"), "DataFrameSource")
    expect_equal(qc$greeting, "Test greeting")
  })

  it("infers table_name from variable name", {
    my_test_data <- new_test_df()
    qc <- querychat(my_test_data, greeting = "Test")
    withr::defer(qc$cleanup())

    expect_equal(
      qc_data_source(qc, "my_test_data")$table_name,
      "my_test_data"
    )
  })

  it("passes all arguments to QueryChat$new()", {
    test_df <- new_test_df()

    qc <- querychat(
      test_df,
      table_name = "custom_name",
      id = "custom_id",
      greeting = "Custom greeting",
      categorical_threshold = 10,
      cleanup = FALSE
    )
    withr::defer(qc$cleanup())

    expect_equal(qc$id, "custom_id")
    expect_equal(qc$greeting, "Custom greeting")
    expect_equal(qc_data_source(qc, "custom_name")$table_name, "custom_name")
  })
})

describe("QueryChat$console()", {
  skip_if_no_dataframe_engine()

  local_mocked_r6_class(
    QueryChat,
    public = list(
      get_client_console = function() {
        private$.client_console
      }
    )
  )

  it("defaults to query-only tools (privacy-focused)", {
    qc <- local_querychat()

    live_console_called <- FALSE
    local_mocked_bindings(
      live_console = function(chat) {
        live_console_called <<- TRUE
      },
      .package = "ellmer"
    )

    qc$console()
    expect_true(live_console_called)

    console_client <- qc$get_client_console()
    expect_s3_class(console_client, "Chat")

    tools <- console_client$get_tools()
    tool_names <- names(tools)
    expect_contains(tool_names, "querychat_query")
  })

  it("persists console client across calls", {
    qc <- local_querychat()

    # Track live_console calls
    live_console_call_count <- 0
    local_mocked_bindings(
      live_console = function(chat) {
        live_console_call_count <<- live_console_call_count + 1
      },
      .package = "ellmer"
    )

    qc$console()
    first_client <- qc$get_client_console()

    qc$console()
    second_client <- qc$get_client_console()

    expect_identical(first_client, second_client)
    expect_equal(live_console_call_count, 2)
  })

  it("creates fresh client when `new = TRUE`", {
    qc <- local_querychat()
    local_mocked_bindings(live_console = identity, .package = "ellmer")

    qc$console()
    first_client <- qc$get_client_console()

    qc$console(new = TRUE)
    second_client <- qc$get_client_console()

    expect_false(identical(first_client, second_client))
  })

  it("allows overriding tools via `tools` parameter", {
    qc <- local_querychat()
    local_mocked_bindings(live_console = identity, .package = "ellmer")

    qc$console(tools = c("update", "query"))

    console_client <- qc$get_client_console()
    expect_s3_class(console_client, "Chat")

    tools <- console_client$get_tools()
    expect_contains(
      names(tools),
      c(
        "querychat_query",
        "querychat_update_dashboard",
        "querychat_reset_dashboard"
      )
    )
  })
})

describe("normalize_data_source()", {
  skip_if_no_dataframe_engine()

  it("returns DataSource objects unchanged", {
    test_df <- new_test_df()
    df_source <- DataFrameSource$new(test_df, "test_df")
    withr::defer(df_source$cleanup())

    result <- normalize_data_source(df_source, "test_df")

    expect_identical(result, df_source)
  })

  it("converts data.frame to DataFrameSource", {
    test_df <- new_test_df()

    result <- normalize_data_source(test_df, "test_df")
    withr::defer(result$cleanup())

    expect_s3_class(result, "DataFrameSource")
    expect_equal(result$table_name, "test_df")
  })

  it("converts DBIConnection to DBISource", {
    test_df <- new_test_df()
    db <- local_sqlite_connection(test_df)

    result <- normalize_data_source(db$conn, "test_table")

    expect_s3_class(result, "DBISource")
    expect_equal(result$table_name, "test_table")
  })

  it("errors with invalid data source types", {
    expect_snapshot(error = TRUE, {
      normalize_data_source("not_a_data_source", "table_name")
    })

    expect_snapshot(error = TRUE, {
      normalize_data_source(list(a = 1, b = 2), "table_name")
    })

    expect_snapshot(error = TRUE, {
      normalize_data_source(NULL, "table_name")
    })
  })
})

test_that("querychat_app() only cleans up data frame sources on exit", {
  local_mocked_r6_class(
    QueryChat,
    public = list(
      initialize = function(..., cleanup) {
        # have to use an option because the code is evaluated in a far-away env
        options(.test_cleanup = cleanup)
      },
      app = function(...) {}
    )
  )
  withr::local_options(rlang_interactive = TRUE)

  withr::with_options(list(.test_cleanup = NULL), {
    test_df <- new_test_df()
    querychat_app(test_df)
    cleanup_result <- getOption(".test_cleanup")
    expect_true(cleanup_result)
  })

  withr::with_options(list(.test_cleanup = NULL), {
    test_ds <- local_data_frame_source(new_test_df())
    querychat_app(test_ds)
    cleanup_result <- getOption(".test_cleanup")
    expect_false(cleanup_result)
  })

  withr::with_options(list(.test_cleanup = NULL), {
    con <- local_sqlite_connection(new_test_df())
    test_ds <- DBISource$new(con$conn, "test_table")
    querychat_app(test_ds)
    cleanup_result <- getOption(".test_cleanup")
    expect_false(cleanup_result)
  })
})

describe("QueryChat$server() client override", {
  skip_if_no_dataframe_engine()

  it("accepts a client parameter", {
    withr::local_envvar(OPENAI_API_KEY = "boop")
    test_df <- new_test_df()
    qc <- QueryChat$new(test_df, table_name = "test_df", greeting = "Test")
    withr::defer(qc$cleanup())

    expect_error(
      qc$server(client = "openai"),
      "must be called within a Shiny server function"
    )
  })
})

describe("QueryChat deferred client with $server()", {
  it("$server() errors when data_source is NULL", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    expect_error(
      qc$server(),
      "must be called within a Shiny server function"
    )
  })

  it("$server(data_source=...) errors without Shiny session", {
    skip_if_no_dataframe_engine()
    qc <- QueryChat$new(NULL, "users", greeting = "Test")

    expect_error(
      qc$server(data_source = new_users_df()),
      "must be called within a Shiny server function"
    )
  })

  it("$server(data_source=...) gives a clear error when no table name can be inferred", {
    skip_if_no_dataframe_engine()
    qc <- QueryChat$new(
      NULL,
      greeting = "Test",
      client = mock_ellmer_chat_client()
    )

    expect_error(
      shiny::testServer(
        function(input, output, session) {
          qc$server(data_source = new_users_df())
        },
        {}
      ),
      "table_name.*required"
    )
  })

  it("$server(data_source=, table_name=) registers under the given name for that session only", {
    skip_if_no_dataframe_engine()
    qc <- QueryChat$new(
      NULL,
      greeting = "Test",
      client = mock_ellmer_chat_client()
    )

    shiny::testServer(
      function(input, output, session) {
        qc$server(data_source = new_users_df(), table_name = "users")
      },
      {
        expect_equal(session$returned$table_names(), "users")
      }
    )
    expect_equal(qc$table_names(), character())
  })

  it("id stays fixed across deferred registration (no desync from an already-rendered UI)", {
    skip_if_no_dataframe_engine()
    qc <- QueryChat$new(
      NULL,
      greeting = "Test",
      client = mock_ellmer_chat_client()
    )
    id_before_server <- qc$id # simulates $ui()/$sidebar() having already rendered

    shiny::testServer(
      function(input, output, session) {
        qc$server(data_source = new_users_df(), table_name = "users")
      },
      {}
    )

    expect_equal(qc$id, id_before_server)
  })

  it("id stays fixed when a table_name was given at $new() too", {
    skip_if_no_dataframe_engine()
    qc <- QueryChat$new(
      NULL,
      "orders",
      greeting = "Test",
      client = mock_ellmer_chat_client()
    )
    id_before_server <- qc$id

    shiny::testServer(
      function(input, output, session) {
        qc$server(data_source = new_users_df(), table_name = "different_name")
      },
      {}
    )

    expect_equal(qc$id, id_before_server)
  })

  it("$server() preserves positional data_source/client call compatibility", {
    skip_if_no_dataframe_engine()
    qc <- QueryChat$new(NULL, "users", greeting = "Test")

    expect_error(
      shiny::testServer(
        function(input, output, session) {
          qc$server(new_users_df(), mock_ellmer_chat_client())
        },
        {}
      ),
      NA
    )
  })

  it("$server(data_source=, table_name=) errors when a DataSource's own name conflicts", {
    skip_if_no_dataframe_engine()
    qc <- QueryChat$new(
      NULL,
      greeting = "Test",
      client = mock_ellmer_chat_client()
    )
    mismatched_source <- local_data_frame_source(new_users_df(), "orders")

    expect_error(
      shiny::testServer(
        function(input, output, session) {
          qc$server(data_source = mismatched_source, table_name = "users")
        },
        {}
      ),
      "table name"
    )
  })

  it("id_override stays NULL for the generic deferred fallback", {
    qc <- QueryChat$new(NULL, greeting = "Test")
    expect_null(qc$id_override)
    expect_equal(qc$id, "querychat")
  })

  it("$add_table() never rewrites $id (it is fixed at construction time)", {
    skip_if_no_dataframe_engine()
    qc <- QueryChat$new(NULL, "placeholder", greeting = "Test")
    id_before <- qc$id

    qc$add_table(new_users_df(), "users")

    expect_equal(qc$id, id_before)
  })
})

describe("QueryChat$add_table()", {
  it("errors when a DataSource's own table_name conflicts with the registration name", {
    skip_if_no_dataframe_engine()
    qc <- QueryChat$new(NULL, greeting = "Test")
    mismatched_source <- local_data_frame_source(new_users_df(), "orders")

    expect_error(
      qc$add_table(mismatched_source, "users"),
      "table name"
    )
    expect_equal(length(qc$table_names()), 0L)
  })

  it("warns but preserves the original error if rollback cleanup fails", {
    skip_if_no_dataframe_engine()
    qc <- local_querychat(new_users_df(), "users", greeting = "hi")

    attempt_add_table <- function() {
      testthat::local_mocked_bindings(
        dbDisconnect = function(...) stop("boom"),
        .package = "DBI"
      )
      testthat::local_mocked_bindings(
        check_source_compatibility = function(...) {
          cli::cli_abort("compat check failed")
        },
        .package = "querychat"
      )
      qc$add_table(new_test_df(), "other")
    }

    expect_warning(
      expect_error(attempt_add_table(), "compat check failed"),
      "Failed to clean up data source"
    )
    expect_equal(qc$table_names(), "users")
  })
})

describe("QueryChat constructor rollback", {
  it("cleans up a querychat-owned source when construction fails after normalization", {
    skip_if_no_dataframe_engine()
    disconnected <- FALSE
    local_mocked_bindings(
      dbDisconnect = function(...) {
        disconnected <<- TRUE
        TRUE
      },
      .package = "DBI"
    )
    local_mocked_bindings(
      check_source_compatibility = function(...) {
        cli::cli_abort("compat check failed")
      },
      .package = "querychat"
    )

    expect_error(
      QueryChat$new(new_users_df(), "users", greeting = "hi"),
      "compat check failed"
    )
    expect_true(disconnected)
  })

  it("leaves a caller-owned DataSource open when construction fails", {
    skip_if_no_dataframe_engine()
    source <- local_data_frame_source(new_users_df(), "users")
    local_mocked_bindings(
      check_source_compatibility = function(...) {
        cli::cli_abort("compat check failed")
      },
      .package = "querychat"
    )

    expect_error(
      QueryChat$new(source, "users", greeting = "hi"),
      "compat check failed"
    )
    expect_true(DBI::dbIsValid(source$conn))
  })
})

describe("QueryChat$add_tables()", {
  local_multi_table_conn <- function(env = parent.frame()) {
    skip_if_not_installed("RSQLite")
    conn <- DBI::dbConnect(RSQLite::SQLite(), ":memory:")
    withr::defer(DBI::dbDisconnect(conn), envir = env)
    DBI::dbWriteTable(
      conn,
      "orders",
      data.frame(id = 1:2, amount = c(9.99, 4.50))
    )
    DBI::dbWriteTable(
      conn,
      "customers",
      data.frame(id = 1:2, name = c("Alice", "Bob"))
    )
    conn
  }

  it("auto-discovery registers all tables", {
    conn <- local_multi_table_conn()
    qc <- QueryChat$new(NULL, "placeholder", greeting = "Test")
    suppressWarnings(qc$add_tables(conn))
    expect_setequal(qc$table_names(), c("orders", "customers"))
  })

  it("explicit tables registers only those", {
    conn <- local_multi_table_conn()
    qc <- QueryChat$new(NULL, "placeholder", greeting = "Test")
    qc$add_tables(conn, tables = "orders")
    expect_equal(qc$table_names(), "orders")
  })

  it("nonexistent table name raises error", {
    conn <- local_multi_table_conn()
    qc <- QueryChat$new(NULL, "placeholder", greeting = "Test")
    expect_error(
      qc$add_tables(conn, tables = "nonexistent"),
      "not found"
    )
  })

  it("duplicate without replace raises error", {
    conn <- local_multi_table_conn()
    qc <- QueryChat$new(NULL, "placeholder", greeting = "Test")
    qc$add_tables(conn, tables = "orders")
    expect_error(
      qc$add_tables(conn, tables = "orders"),
      "already exists"
    )
  })

  it("replace = TRUE on existing table succeeds", {
    conn <- local_multi_table_conn()
    qc <- QueryChat$new(NULL, "placeholder", greeting = "Test")
    qc$add_tables(conn, tables = "orders")
    expect_no_error(qc$add_tables(conn, tables = "orders", replace = TRUE))
    expect_true("orders" %in% qc$table_names())
  })

  it("non-DBI argument raises error", {
    qc <- QueryChat$new(NULL, "placeholder", greeting = "Test")
    expect_error(
      qc$add_tables(new_test_df()),
      "DBIConnection"
    )
  })

  it("empty tables vector raises error", {
    conn <- local_multi_table_conn()
    qc <- QueryChat$new(NULL, "placeholder", greeting = "Test")
    expect_error(
      qc$add_tables(conn, tables = character(0)),
      "No tables found"
    )
  })

  it("system prompt built exactly once for multiple tables", {
    conn <- local_multi_table_conn()
    qc <- QueryChat$new(NULL, "placeholder", greeting = "Test")
    warns <- character(0)
    withCallingHandlers(
      qc$add_tables(conn),
      warning = function(w) {
        warns <<- c(warns, conditionMessage(w))
        invokeRestart("muffleWarning")
      }
    )
    multi_table_warns <- warns[grepl("Multiple tables", warns)]
    expect_length(multi_table_warns, 1L)
  })

  it("failed $add_tables() after a session started does not warn about the late change", {
    skip_if_no_dataframe_engine()
    conn <- local_multi_table_conn()
    qc <- local_querychat(new_users_df(), "users", greeting = "hi")
    qc$.__enclos_env__$private$.sessions_started <- TRUE

    # Mixing DBI sources with the existing data-frame source fails validation;
    # a change that never took effect must not warn about sessions missing it.
    warns <- character(0)
    withCallingHandlers(
      expect_error(qc$add_tables(conn), "same type"),
      warning = function(w) {
        warns <<- c(warns, conditionMessage(w))
        invokeRestart("muffleWarning")
      }
    )
    expect_false(any(grepl("after a session has started", warns)))
    expect_equal(qc$table_names(), "users")
  })

  it("rejected destructive $add_tables() after a session started leaves the instance untouched", {
    conn <- local_multi_table_conn()
    qc <- QueryChat$new(NULL, "placeholder", greeting = "Test")
    suppressWarnings(qc$add_tables(conn))
    old_set <- qc$.__enclos_env__$private$.table_set
    qc$.__enclos_env__$private$.sessions_started <- TRUE

    expect_error(
      qc$add_tables(conn, tables = "orders", replace = TRUE),
      "replace or remove"
    )
    expect_identical(qc$.__enclos_env__$private$.table_set, old_set)
    expect_setequal(qc$table_names(), c("orders", "customers"))
  })
})

describe("QueryChat table changes after a session has started", {
  it("warns when adding a new table and keeps the old set for $cleanup()", {
    skip_if_no_dataframe_engine()
    qc <- local_querychat(new_users_df(), "users", greeting = "hi")
    old_set <- qc$.__enclos_env__$private$.table_set
    old_set$executor()
    qc$.__enclos_env__$private$.sessions_started <- TRUE

    expect_warning(
      qc$add_table(new_test_df(), "other"),
      "after a session has started"
    )

    expect_equal(qc$table_names(), c("users", "other"))
    expect_identical(
      qc$.__enclos_env__$private$.superseded_table_sets[[1]],
      old_set
    )
    expect_true(old_set$executor_built())
    qc$cleanup()
    expect_length(qc$.__enclos_env__$private$.superseded_table_sets, 0)
  })

  it("errors when replacing an existing table", {
    skip_if_no_dataframe_engine()
    qc <- local_querychat(new_users_df(), "users", greeting = "hi")
    qc$.__enclos_env__$private$.sessions_started <- TRUE

    expect_error(
      qc$add_table(new_test_df(), "users", replace = TRUE),
      "replace or remove"
    )
    expect_length(qc$.__enclos_env__$private$.superseded_table_sets, 0)
  })

  it("errors when removing a table", {
    skip_if_not_installed("duckdb")
    qc <- local_querychat(new_users_df(), "users", greeting = "hi")
    qc$add_table(new_test_df(), "other")
    qc$.__enclos_env__$private$.sessions_started <- TRUE

    expect_error(qc$remove_table("other"), "replace or remove")
    expect_equal(qc$table_names(), c("users", "other"))
  })

  it("closes a replaced source immediately before any session starts", {
    skip_if_no_dataframe_engine()
    qc <- local_querychat(new_users_df(), "users", greeting = "hi")
    old_source <- qc_data_source(qc, "users")

    qc$add_table(new_test_df(), "users", replace = TRUE)

    expect_false(DBI::dbIsValid(old_source$conn))
  })

  it("does not mark sessions as started when $server() fails", {
    skip_if_no_dataframe_engine()
    qc <- local_querychat(new_users_df(), "users", greeting = "hi")
    local_mocked_bindings(
      mod_server = function(...) stop("boom"),
      .package = "querychat"
    )

    expect_error(
      shiny::testServer(function(input, output, session) qc$server(), {}),
      "boom"
    )

    expect_false(qc$.__enclos_env__$private$.sessions_started)
    expect_no_warning(
      qc$add_table(new_test_df(), "other"),
      message = "after a session has started"
    )
  })
})

describe("auto_fill_data_description()/resolve_data_description() parity", {
  # A DataFrameSource subclass that infers a description the way PinSource
  # does (from its own metadata), without depending on the pins package. All
  # tables in a set must share the same source class, so both the
  # description-bearing table and the second table use this same class.
  DescribedDataFrameSource <- R6::R6Class(
    "DescribedDataFrameSource",
    inherit = DataFrameSource,
    public = list(
      description = "",
      get_data_description = function() self$description
    )
  )

  local_described_source <- function(
    description = "",
    data = new_test_df(),
    table_name = "primary",
    env = parent.frame()
  ) {
    source <- DescribedDataFrameSource$new(data, table_name)
    source$description <- description
    withr::defer(source$cleanup(), envir = env)
    source
  }

  it("keeps a single source's inferred description once a second table is added, identically via $add_table() and $server(data_source=)", {
    skip_if_no_dataframe_engine()

    # Instance path: $add_table() adds a second table to a single-source
    # instance that had inferred a description from its only source.
    qc <- local_querychat(
      local_described_source("Motor Trend Cars"),
      "primary",
      greeting = "hi"
    )
    instance_desc_before <- qc$.__enclos_env__$private$.table_set$data_description
    expect_equal(instance_desc_before, "Motor Trend Cars")

    qc$add_table(
      local_described_source(data = new_metrics_df(), table_name = "secondary"),
      "secondary"
    )
    instance_desc_after <- qc$.__enclos_env__$private$.table_set$data_description
    expect_equal(instance_desc_after, "Motor Trend Cars")

    # Session path: $server(data_source=) builds an equivalent two-table set
    # for one session, starting from the same single inferred-description
    # instance state. Before the fix, this produced NULL instead of the
    # stale "Motor Trend Cars" description the instance path kept.
    qc2 <- local_querychat(
      local_described_source("Motor Trend Cars"),
      "primary",
      greeting = "hi",
      client = mock_ellmer_chat_client()
    )
    calls <- new.env(parent = emptyenv())
    calls$args <- list()
    testthat::local_mocked_bindings(
      mod_server = function(id, ...) {
        calls$args[[length(calls$args) + 1L]] <- list(...)
        list()
      },
      .package = "querychat"
    )
    session <- shiny::MockShinySession$new()
    withr::defer(if (!session$isClosed()) session$close())
    shiny::withReactiveDomain(
      session,
      qc2$server(
        data_source = local_described_source(
          data = new_metrics_df(),
          table_name = "secondary"
        ),
        table_name = "secondary"
      )
    )

    session_table_set <- calls$args[[1]]$table_set
    expect_equal(session_table_set$data_description, instance_desc_after)
  })

  it("rejected destructive $add_table() after a session started leaves the data description untouched", {
    skip_if_no_dataframe_engine()

    qc <- local_querychat(
      local_described_source("Motor Trend Cars", table_name = "primary"),
      "primary",
      greeting = "hi"
    )
    desc_before <- qc$.__enclos_env__$private$.data_description
    mode_before <- qc$.__enclos_env__$private$.data_description_mode
    expect_equal(desc_before, "Motor Trend Cars")
    expect_equal(mode_before, "inferred")

    qc$.__enclos_env__$private$.sessions_started <- TRUE

    expect_error(
      qc$add_table(
        local_described_source(table_name = "primary"),
        "primary",
        replace = TRUE
      ),
      "replace or remove"
    )

    expect_equal(qc$.__enclos_env__$private$.data_description, desc_before)
    expect_equal(
      qc$.__enclos_env__$private$.data_description_mode,
      mode_before
    )
  })
})

describe("QueryChatGreeter", {
  skip_if_no_dataframe_engine()

  local_multi_table_conn_greeter <- function(env = parent.frame()) {
    skip_if_not_installed("RSQLite")
    conn <- DBI::dbConnect(RSQLite::SQLite(), ":memory:")
    withr::defer(DBI::dbDisconnect(conn), envir = env)
    DBI::dbWriteTable(
      conn,
      "orders",
      data.frame(id = 1:2, amount = c(9.99, 4.50))
    )
    DBI::dbWriteTable(
      conn,
      "customers",
      data.frame(id = 1:2, name = c("Alice", "Bob"))
    )
    conn
  }

  it("constructor table is always present in greeter$tables", {
    qc <- local_querychat(new_test_df(), "test_table", greeting = "hi")
    expect_true("test_table" %in% qc$greeter$tables)
  })

  it("user-supplied greeting survives construction and mutation of greeter fields", {
    qc <- local_querychat(
      new_test_df(),
      "test_table",
      greeting = "Preset greeting"
    )
    expect_equal(qc$greeting, "Preset greeting")

    qc$greeter$tables <- c("test_table", "other")
    expect_equal(qc$greeting, "Preset greeting")

    qc$greeter$prompt <- "New prompt text"
    expect_equal(qc$greeting, "Preset greeting")
  })

  it("add_table with include_in_greeting = TRUE adds to greeter$tables", {
    qc <- local_querychat(new_test_df(), "base_table", greeting = "hi")
    extra <- new_test_df()
    qc$add_table(extra, "extra_table", include_in_greeting = TRUE)
    expect_true("extra_table" %in% qc$greeter$tables)
  })

  it("add_table with default include_in_greeting does NOT add to greeter$tables", {
    qc <- local_querychat(new_test_df(), "base_table", greeting = "hi")
    extra <- new_test_df()
    qc$add_table(extra, "hidden_table")
    expect_false("hidden_table" %in% qc$greeter$tables)
  })

  it("add_table with non-logical include_in_greeting errors", {
    qc <- local_querychat(new_test_df(), "base_table", greeting = "hi")
    extra <- new_test_df()
    expect_error(
      qc$add_table(extra, "extra_table", include_in_greeting = "yes"),
      "include_in_greeting"
    )
  })

  it("add_tables with include_in_greeting = TRUE adds all tables", {
    conn <- local_multi_table_conn_greeter()
    qc <- QueryChat$new(NULL, "placeholder", greeting = "hi")
    suppressWarnings(qc$add_tables(conn, include_in_greeting = TRUE))
    expect_true("orders" %in% qc$greeter$tables)
    expect_true("customers" %in% qc$greeter$tables)
  })

  it("add_tables with include_in_greeting = FALSE adds no tables to greeter", {
    conn <- local_multi_table_conn_greeter()
    qc <- QueryChat$new(NULL, "placeholder", greeting = "hi")
    suppressWarnings(qc$add_tables(conn, include_in_greeting = FALSE))
    expect_false("orders" %in% qc$greeter$tables)
    expect_false("customers" %in% qc$greeter$tables)
  })

  it("add_tables with include_in_greeting as character includes only named subset", {
    conn <- local_multi_table_conn_greeter()
    qc <- QueryChat$new(NULL, "placeholder", greeting = "hi")
    suppressWarnings(qc$add_tables(conn, include_in_greeting = "orders"))
    expect_true("orders" %in% qc$greeter$tables)
    expect_false("customers" %in% qc$greeter$tables)
  })

  it("add_tables with non-logical, non-character include_in_greeting errors", {
    conn <- local_multi_table_conn_greeter()
    qc <- QueryChat$new(NULL, "placeholder", greeting = "hi")
    expect_error(
      suppressWarnings(qc$add_tables(conn, include_in_greeting = 1)),
      "include_in_greeting"
    )
  })

  it("add_tables leaves state unchanged when include_in_greeting is invalid", {
    conn <- local_multi_table_conn_greeter()
    qc <- QueryChat$new(NULL, "placeholder", greeting = "hi")
    expect_error(
      suppressWarnings(qc$add_tables(conn, include_in_greeting = 1)),
      "include_in_greeting"
    )
    expect_false("orders" %in% qc$greeter$tables)
    expect_false("customers" %in% qc$greeter$tables)
    suppressWarnings(qc$add_tables(conn, include_in_greeting = TRUE))
    expect_true("orders" %in% qc$greeter$tables)
    expect_true("customers" %in% qc$greeter$tables)
  })

  it("greeting prompt omits dicts that describe only excluded tables", {
    conn <- local_multi_table_conn_greeter()
    orders_yaml <- withr::local_tempfile(fileext = ".yaml")
    writeLines(
      c(
        "name: orders_dict",
        "description: ORDERS_DICT_DESC",
        "tables:",
        "  - name: orders",
        "    description: Orders info"
      ),
      orders_yaml
    )
    customers_yaml <- withr::local_tempfile(fileext = ".yaml")
    writeLines(
      c(
        "name: customers_dict",
        "description: CUSTOMERS_DICT_DESC",
        "tables:",
        "  - name: customers",
        "    description: Customers info"
      ),
      customers_yaml
    )

    qc <- QueryChat$new(
      NULL,
      "placeholder",
      greeting = "hi",
      data_dict = list(orders_yaml, customers_yaml)
    )
    qc$add_tables(conn, include_in_greeting = "orders")

    prompt <- qc$greeter$build_client()$get_system_prompt()
    expect_true(grepl("ORDERS_DICT_DESC", prompt))
    expect_false(grepl("CUSTOMERS_DICT_DESC", prompt))
  })

  it("greeting prompt keeps a global dict description but drops relationships/glossary", {
    conn <- local_multi_table_conn_greeter()
    global_yaml <- withr::local_tempfile(fileext = ".yaml")
    writeLines(
      c(
        "name: domain",
        "description: GLOBAL_DOMAIN_DESC",
        "glossary:",
        "  ARR: GLOSSARY_ARR_DEF"
      ),
      global_yaml
    )
    orders_yaml <- withr::local_tempfile(fileext = ".yaml")
    writeLines(
      c(
        "name: orders_dict",
        "description: ORDERS_DICT_DESC",
        "tables:",
        "  - name: orders",
        "    description: Orders info",
        "relationships:",
        "  - join: orders.id = customers.id",
        "    description: REL_DESC"
      ),
      orders_yaml
    )

    qc <- QueryChat$new(
      NULL,
      "placeholder",
      greeting = "hi",
      data_dict = list(global_yaml, orders_yaml)
    )
    qc$add_tables(conn, include_in_greeting = "orders")

    prompt <- qc$greeter$build_client()$get_system_prompt()
    expect_true(grepl("GLOBAL_DOMAIN_DESC", prompt))
    expect_true(grepl("ORDERS_DICT_DESC", prompt))
    expect_false(grepl("GLOSSARY_ARR_DEF", prompt))
    expect_false(grepl("REL_DESC", prompt))
  })

  it("generate_greeting() uses greeting system prompt, writes to qc$greeting, returns text", {
    client <- mock_ellmer_chat_client(
      public = list(
        chat = function(message, ...) {
          expect_equal(message, GREETING_PROMPT)
          "Hello from greeting mock!"
        }
      )
    )

    qc <- QueryChat$new(new_test_df(), "test_table", client = client)
    withr::defer(qc$cleanup())

    greeting_client <- qc$greeter$build_client()
    greeting_system_prompt <- greeting_client$get_system_prompt()
    expect_false(grepl("querychat_get_schema", greeting_system_prompt))
    expect_true(grepl("test_table", greeting_system_prompt))

    result <- qc$generate_greeting()

    expect_equal(result, "Hello from greeting mock!")
    expect_equal(qc$greeting, "Hello from greeting mock!")
  })

  it("generate_greeting() with empty greeter$tables succeeds without error", {
    client <- mock_ellmer_chat_client(
      public = list(
        chat = function(message, ...) "Generic greeting with no tables."
      )
    )

    qc <- QueryChat$new(new_test_df(), "test_table", client = client)
    withr::defer(qc$cleanup())

    qc$greeter$tables <- character()

    prompt <- qc$greeter$build_client()$get_system_prompt()
    expect_false(grepl("following tables", prompt))
    expect_false(grepl("SQL SQL", prompt))

    expect_no_error(qc$generate_greeting())
    expect_equal(qc$greeting, "Generic greeting with no tables.")
  })

  it("greeting prompt keeps a global dict description with no tables included", {
    global_yaml <- withr::local_tempfile(fileext = ".yaml")
    writeLines(
      c(
        "name: domain",
        "description: GLOBAL_DOMAIN_DESC",
        "glossary:",
        "  ARR: GLOSSARY_ARR_DEF"
      ),
      global_yaml
    )

    qc <- QueryChat$new(
      new_test_df(),
      "test_table",
      greeting = "hi",
      data_dict = list(global_yaml)
    )
    withr::defer(qc$cleanup())
    qc$greeter$tables <- character()

    prompt <- qc$greeter$build_client()$get_system_prompt()
    expect_true(grepl("GLOBAL_DOMAIN_DESC", prompt))
    expect_false(grepl("GLOSSARY_ARR_DEF", prompt))
    expect_false(grepl("following tables", prompt))
  })

  it("remove_table prunes the table from greeter$tables", {
    conn <- local_multi_table_conn_greeter()
    qc <- QueryChat$new(NULL, "placeholder", greeting = "hi")
    suppressWarnings(qc$add_tables(conn, include_in_greeting = TRUE))
    expect_true("orders" %in% qc$greeter$tables)

    qc$remove_table("orders")
    expect_false("orders" %in% qc$greeter$tables)
    expect_true("customers" %in% qc$greeter$tables)
  })
})

describe("QueryChat$page()", {
  skip_if_not_installed("shinychat", minimum_version = "0.5.0")

  it("renders a full-window page with a namespaced chat root", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    html <- as.character(qc$page("Test App"))

    # The chat root ID must match what $server() (i.e., mod_server) expects
    expect_true(grepl('id="querychat_users-chat"', html, fixed = TRUE))
    # The page shell derives its IDs from the chat ID
    expect_true(grepl('id="querychat_users-chat_page"', html, fixed = TRUE))
  })

  it("adds the querychat class to the chat root, merging user classes", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")

    # Assert class tokens are present regardless of order, since shinychat
    # controls how classes are ordered/merged
    class_attrs <- function(html) {
      regmatches(html, gregexpr('class="[^"]*"', html))[[1]]
    }

    html <- as.character(qc$page("Test App"))
    expect_true(any(grepl("\\bquerychat\\b", class_attrs(html))))

    html_extra <- as.character(qc$page("Test App", class = "extra"))
    attrs <- class_attrs(html_extra)
    expect_true(any(
      grepl("\\bquerychat\\b", attrs) & grepl("\\bextra\\b", attrs)
    ))
  })

  it("respects a custom id", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    html <- as.character(qc$page("Test App", id = "custom"))
    expect_true(grepl('id="custom-chat"', html, fixed = TRUE))
  })

  it("includes the handoff panel", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    # mod_server() always wires handoff_server(), so the panel must exist
    html <- as.character(qc$page("Test App"))
    expect_true(grepl(
      'id="querychat_users-handoff_download"',
      html,
      fixed = TRUE
    ))
  })

  it("includes the querychat HTML dependency", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    deps <- htmltools::findDependencies(qc$page("Test App"))
    expect_true("querychat" %in% vapply(deps, `[[`, "", "name"))
  })

  it("rejects page-owned chat_ui arguments", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    expect_error(qc$page("Test App", height = "100px"), "owns")
  })

  it("injects dependencies and the handoff panel via the chat footer", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    html <- as.character(qc$page("Test App"))
    expect_true(grepl("shiny-chat-footer", html, fixed = TRUE))
    expect_true(grepl("querychat-extras", html, fixed = TRUE))
    expect_true(grepl(
      'id="querychat_users-handoff_download"',
      html,
      fixed = TRUE
    ))
  })

  it("merges user-supplied footer content", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    html <- as.character(qc$page(
      "Test App",
      footer = htmltools::div(id = "my-footer")
    ))
    expect_true(grepl('id="my-footer"', html, fixed = TRUE))
    expect_true(grepl("querychat-extras", html, fixed = TRUE))
  })
})

describe("QueryChat$app_obj()", {
  skip_if_not_installed("shinychat", minimum_version = "0.5.0")
  skip_if_not_installed("DT")
  skip_if_no_dataframe_engine()

  it("builds the app UI on page_chat() with a closed data drawer", {
    qc <- QueryChat$new(new_test_df(), "test_df", greeting = "Test")
    withr::defer(qc$cleanup())

    app <- qc$app_obj()
    # shiny.appobj doesn't expose the UI function; it's closed over by
    # httpHandler
    ui <- get("ui", envir = environment(app$httpHandler))
    html <- as.character(ui(NULL))

    # Chat-primary page layout (page_chat), not the old page_sidebar dashboard
    expect_true(grepl('id="querychat_test_df-chat_page"', html, fixed = TRUE))

    # The data table is the drawer's primary content
    drawer <- regmatches(html, regexpr("<shiny-chat-drawer[^>]*>", html))
    expect_true(nchar(drawer) > 0)
    # htmltools drops FALSE-valued attributes; no `open` means initially
    # closed (auto-opened server-side when a query lands)
    expect_false(grepl("open=", drawer, fixed = TRUE))
    expect_true(grepl(
      'width="calc(min(clamp(360px, 55vw, 720px), 100%))"',
      drawer,
      fixed = TRUE
    ))
    expect_true(grepl('id="dt"', html, fixed = TRUE))
    # SQL editor is a second-class citizen: tucked into the data card's
    # footer behind a "Show Query" toggle, not its own top-level card
    expect_true(grepl('id="sql_output"', html, fixed = TRUE))
    expect_true(grepl('class="querychat-show-query-btn', html, fixed = TRUE))
    expect_true(grepl(
      'data-querychat-action="show-query"',
      html,
      fixed = TRUE
    ))
    expect_true(grepl('id="ui_reset"', html, fixed = TRUE))
    expect_true(grepl('title="Data Sources"', drawer, fixed = TRUE))
    # A single-table app has nothing to browse on demand, so no accordion
    expect_false(grepl('id="data_sources_accordion"', html, fixed = TRUE))

    # Handoff panel still present via the page extras
    expect_true(grepl(
      'id="querychat_test_df-handoff_download"',
      html,
      fixed = TRUE
    ))
  })

  it("adds a static data-sources accordion when there's more than one table", {
    qc <- QueryChat$new(new_test_df(), "orders", greeting = "Test")
    withr::defer(qc$cleanup())
    qc$add_table(new_users_df(), "customers")

    app <- qc$app_obj()
    ui <- get("ui", envir = environment(app$httpHandler))
    html <- as.character(ui(NULL))

    expect_true(grepl('id="data_sources_accordion"', html, fixed = TRUE))
    for (name in c("orders", "customers")) {
      expect_true(grepl(paste0('id="dt_', name, '"'), html, fixed = TRUE))
      expect_true(grepl(
        paste0('id="active_badge_', name, '"'),
        html,
        fixed = TRUE
      ))
      expect_true(grepl(
        paste0('data-target="sql_query_section_', name, '"'),
        html,
        fixed = TRUE
      ))
      expect_true(grepl(
        paste0('id="sql_query_section_', name, '"'),
        html,
        fixed = TRUE
      ))
    }
    # The pinned "active table" card is unaffected by the accordion
    expect_true(grepl('id="dt"', html, fixed = TRUE))
    expect_true(grepl('id="ui_reset"', html, fixed = TRUE))
  })
})

describe("QueryChat$ui()", {
  skip_if_not_installed("shinychat", minimum_version = "0.5.0")

  it("injects dependencies and the handoff panel via the chat footer", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    html <- as.character(qc$ui())
    expect_true(grepl("shiny-chat-footer", html, fixed = TRUE))
    expect_true(grepl("querychat-extras", html, fixed = TRUE))
    deps <- htmltools::findDependencies(qc$ui())
    expect_true("querychat" %in% vapply(deps, `[[`, "", "name"))
  })

  it("merges user-supplied footer content", {
    qc <- QueryChat$new(NULL, "users", greeting = "Test")
    html <- as.character(qc$ui(footer = htmltools::div(id = "my-footer")))
    expect_true(grepl('id="my-footer"', html, fixed = TRUE))
    expect_true(grepl("querychat-extras", html, fixed = TRUE))
  })
})
