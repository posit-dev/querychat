Look up the values in one column

For a text column, returns its distinct values. For a numeric or date column, returns its minimum and maximum.

**When to use this tool:**

- Before filtering on a text column that has no categorical values listed in the schema, even if it has examples
- When a request depends on a numeric or date column's range (e.g., relative dates or percentages) and the schema doesn't list it, or shows `?` for the end you need
