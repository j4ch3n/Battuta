"""The SQL the marketing service sends to a landing page's D1 database. Constants only.

The count names no personal field and returns only the total. The start date is the only parameter, and the filter is
added only when a start date is given. This is SQL for an app's sign-up table, not Google Ads query text (GAQL).
"""

ALL_TIME_SQL = "SELECT COUNT(*) AS total FROM sign_ups"
SINCE_SQL = f"{ALL_TIME_SQL} WHERE created_at >= ?"
