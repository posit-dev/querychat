#' Data Source Base Class
#'
#' @description
#' An abstract R6 class defining the interface that custom QueryChat data
#' sources must implement. This class should not be instantiated directly;
#' instead, use one of its concrete implementations like [DataFrameSource] or
#' [DBISource].
#'
#' @examples
#' MyDataSource <- R6::R6Class(
#'   "MyDataSource",
#'   inherit = DataSource,
#'   public = list(
#'     initialize = function(table_name) {
#'       self$table_name <- table_name
#'     }
#'     # Implement abstract methods here...
#'   )
#' )
#'
#' @export
DataSource <- R6::R6Class(
  "DataSource",
  private = list(
    colnames = NULL
  ),
  public = list(
    #' @field table_name Name of the table to be used in SQL queries
    table_name = NULL,

    #' @description
    #' Get the database type
    #'
    #' @return A string describing the database type (e.g., "DuckDB", "SQLite")
    get_db_type = function() {
      cli::cli_abort(
        "{.fn get_db_type} must be implemented by subclass",
        class = "not_implemented_error"
      )
    },

    #' @description
    #' Get schema information about the table
    #'
    #' @param categorical_threshold Maximum number of unique values for a text
    #'   column to be considered categorical. Only used by data frame and pin
    #'   sources.
    #' @return A string containing schema information formatted for LLM prompts
    get_schema = function(categorical_threshold = 20, table_spec = NULL) {
      cli::cli_abort(
        "{.fn get_schema} must be implemented by subclass",
        class = "not_implemented_error"
      )
    },

    get_schema_result = function(
      categorical_threshold = 20,
      table_spec = NULL
    ) {
      cli::cli_abort(
        "{.fn get_schema_result} must be implemented by subclass",
        class = "not_implemented_error"
      )
    },

    #' @description
    #' Execute a SQL query and return results
    #'
    #' @param query SQL query string to execute
    #' @return A data frame containing query results
    execute_query = function(query) {
      cli::cli_abort(
        "{.fn execute_query} must be implemented by subclass",
        class = "not_implemented_error"
      )
    },

    #' @description
    #' Test a SQL query by fetching only one row
    #'
    #' @param query SQL query string to test
    #' @param require_all_columns If `TRUE`, validates that the result includes
    #'   all original table columns (default: `FALSE`)
    #' @return A data frame containing one row of results (or empty if no
    #'   matches)
    test_query = function(query, require_all_columns = FALSE) {
      cli::cli_abort(
        "{.fn test_query} must be implemented by subclass",
        class = "not_implemented_error"
      )
    },

    #' @description
    #' Execute a SQL query and return at most its first `n` rows. The default
    #' truncates the result of `$execute_query()`.
    #'
    #' @param query SQL query string
    #' @param n Maximum number of rows to return
    #' @return A data frame with at most `n` rows
    fetch_rows = function(query, n) {
      utils::head(as.data.frame(self$execute_query(query)), n)
    },

    #' @description
    #' Look up the distinct values of a text column, or the range of a numeric
    #' or date column. The default uses `$execute_query()`.
    #'
    #' @param column Name of the column
    #' @param search For text columns, only return values containing every word
    #'   in this string, ignoring case
    #' @param limit Maximum number of values to return
    #' @return A list with elements `kind` (`"text"`, `"range"`, or `"other"`),
    #'   `sql_type`, `values`, and `range`
    lookup_column = function(column, search = NULL, limit) {
      ansi <- DBI::ANSI()
      table <- DBI::dbQuoteIdentifier(ansi, self$table_name)
      sample_data <- self$fetch_rows(
        paste("SELECT * FROM", table, "LIMIT 1"),
        1
      )
      lookup_column(
        vapply(sample_data, function(col) class(col)[1], character(1)),
        column,
        search = search,
        limit = limit,
        table = table,
        quote_conn = ansi,
        supports_limit = TRUE,
        fetch = self$fetch_rows
      )
    },

    #' @description
    #' Get the unfiltered data as a data frame
    #'
    #' @return A data frame containing all data from the table
    get_data = function() {
      cli::cli_abort(
        "{.fn get_data} must be implemented by subclass",
        class = "not_implemented_error"
      )
    },

    #' @description
    #' Get a human-readable data description for the system prompt.
    #'
    #' Subclasses may override this to provide metadata-derived descriptions
    #' (e.g., pin title/description). The default returns an empty string.
    #'
    #' @return A string, or empty string if no description is available.
    get_data_description = function() {
      ""
    },

    #' @description
    #' Release resources this data source created. Only resources querychat
    #' opened itself are closed (for example the in-memory DuckDB connection a
    #' [DataFrameSource] creates). Connections passed in by the caller are
    #' never closed; their lifecycle stays with the caller.
    #'
    #' @return NULL (invisibly)
    cleanup = function() {
      cli::cli_abort(
        "{.fn cleanup} must be implemented by subclass",
        class = "not_implemented_error"
      )
    }
  )
)

# Helper Functions -------------------------------------------------------------

is_data_source <- function(x) {
  inherits(x, "DataSource")
}
