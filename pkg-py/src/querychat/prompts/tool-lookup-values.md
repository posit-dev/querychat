Look up the values in one column

For a text column, returns its distinct values. For a numeric or date column, returns its minimum and maximum.

**When to use this tool:**

- Before filtering on a text column that has no categorical values listed in the schema, even if it has examples
- When a request depends on a numeric or date column's range (e.g., relative dates or percentages) and the schema doesn't list it, or shows `?` for the end you need

Parameters
----------
table_name
    The name of the table. Must match one of the table names shown in the system prompt.
column
    The name of the column, exactly as shown in the schema.
search
    Optional, text columns only. Return only values containing every word in this text, ignoring case. Use a short, distinctive part of the value, since stored values may be abbreviated or punctuated differently.

Returns
-------
:
    The column's distinct values (up to 20), or its range.
