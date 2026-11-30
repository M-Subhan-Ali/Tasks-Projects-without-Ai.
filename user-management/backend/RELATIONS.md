# Relations, Queries and the N+1 Problem

Users and departments are a **one-to-many** relationship: one department has many
users, and a user has at most one department (`users.department_id`, nullable).

```
departments                    users
───────────                    ─────
id  ◄──────────────────────────  department_id   (many users → one department)
name (unique)
created_at
```

In SQLAlchemy both sides are `relationship()`s (`app/models.py`):

| Side | Attribute | Type |
|---|---|---|
| `Department` | `users` | `list[User]` (one-to-many) |
| `User` | `department` | `Department \| None` (many-to-one) |

---

## 1. Filtering users by department, in SQL

`GET /users?department_id=3` adds one condition to the query's `WHERE` clause
(`user_repository._active_user_filters`):

```sql
SELECT count(*) FROM users
WHERE users.is_deleted IS 0 AND users.department_id = ?

SELECT users.*, departments_1.*
FROM users LEFT OUTER JOIN departments AS departments_1 ON departments_1.id = users.department_id
WHERE users.is_deleted IS 0 AND users.department_id = ?
ORDER BY users.id LIMIT ? OFFSET ?
```

- The database does the filtering (helped by the index `ix_users_department_id`), so
  only the rows of one page ever reach Python. Fetching every user and filtering in
  Python would load the whole table into memory on every request.
- It combines with `search`, `page` and `limit`, and `total` counts only the matches.
- An id that matches no department returns an empty page (200), like a search that
  matches nobody. A malformed id (`0`, `-1`, `abc`) is a 422.

## 2. User count per department: one `GROUP BY` query

`GET /departments` returns each department with `user_count` from a **single** query
(`department_repository.list_with_user_counts`):

```sql
SELECT departments.id, departments.name, departments.created_at, count(users.id)
FROM departments
LEFT OUTER JOIN users ON users.department_id = departments.id AND users.is_deleted IS 0
GROUP BY departments.id
ORDER BY departments.id
```

- `LEFT OUTER JOIN`: departments with no users are still listed, with `count = 0`.
- The `is_deleted` condition is in the `ON` clause, not in `WHERE`. In `WHERE` it would
  drop the empty departments from the result.
- The slow way would be one `SELECT count(*) ... WHERE department_id = ?` per
  department, inside a Python loop: 1 + D queries for D departments.

Measured: `GET /departments` runs **2 queries** (1 for the login check + this one)
with 1 department and with 21 departments.

---

## 3. The N+1 problem

### What it is

You run **1** query to load a list of N rows, and then the code touches a relationship
on each row. If the relationship is loaded **lazily** (SQLAlchemy's default), each touch
runs its own query: **N** more queries. That is **N + 1** queries for one list.

Here, every user in the `GET /users` response includes its department:

```python
for user in users:                   # 1 query loaded the users
    user.department.name             # 1 more query PER user (lazy load)
```

It's easy to miss: the code looks like a simple loop, the page looks fine with 5 test
users, and each query is fast. But the number of queries grows with the page size. With
50 users per page it is 50 extra round trips to the database on every request.

### How it was measured

The SQL each request sends can be seen in two ways:

1. **`echo=True`** (temporary, for this exercise): in `app/database.py`
   ```python
   engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False}, echo=True)
   ```
   Restart the API, load the users page, and count the `SELECT` lines printed for that one
   request. Remove `echo=True` afterwards: it is noisy and prints query values.
2. **`LOG_SQL=true`** in `backend/.env` does the same through the logging setup, with the
   request ID on every line, so the queries of one request are easy to pick out.

For exact numbers, an SQLAlchemy event listener counted every statement of one
`GET /users` request, with each user in a different department (the worst case). The
automated test `tests/test_relations.py` uses the same listener.

### Before the fix

`User.department` was a plain lazy `relationship()` and the users query loaded only users:

| Users on the page | SQL queries for one `GET /users` |
|---|---|
| 1 | 4 |
| 5 | 8 |
| 10 | 13 |
| 50 | 53 (3 + 50, from the same pattern; 1, 5 and 10 were measured) |

The queries for 10 users:

```
 1. SELECT accounts.* FROM accounts WHERE accounts.id = ?            ← who is logged in
 2. SELECT count(*) FROM users WHERE users.is_deleted IS 0             ← total for paging
 3. SELECT users.* FROM users WHERE ... ORDER BY users.id LIMIT ?      ← the page
 4. SELECT departments.* FROM departments WHERE departments.id = ?     ← user 1's department
 5. SELECT departments.* FROM departments WHERE departments.id = ?     ← user 2's department
 …
13. SELECT departments.* FROM departments WHERE departments.id = ?     ← user 10's department
```

Queries 1–3 are the fixed work. Queries 4–13 are the "+N": one per user. **Yes, the
application had an N+1 problem.**

### After the fix

| Users on the page | SQL queries for one `GET /users` |
|---|---|
| 1 | 3 |
| 10 | 3 |
| 50 | 3 |

```
1. SELECT accounts.* FROM accounts WHERE accounts.id = ?
2. SELECT count(*) FROM users WHERE users.is_deleted IS 0
3. SELECT users.*, departments_1.id, departments_1.name, departments_1.created_at
   FROM users LEFT OUTER JOIN departments AS departments_1 ON departments_1.id = users.department_id
   WHERE users.is_deleted IS 0 ORDER BY users.id LIMIT ? OFFSET ?
```

The number of queries no longer depends on the number of users. `GET /users/{id}` is
2 queries (login + the user joined with its department).

### How the fix works

`app/repositories/user_repository.py` tells SQLAlchemy to load the department **eagerly**,
in the same query as the users:

```python
WITH_DEPARTMENT = joinedload(User.department)

select(User).options(WITH_DEPARTMENT).where(...).order_by(User.id).offset(...).limit(...)
db.get(User, user_id, options=[WITH_DEPARTMENT])
```

`joinedload` adds a `LEFT OUTER JOIN departments` to the users query. Each row then
carries the user **and** its department, and SQLAlchemy fills in `user.department` as
the rows arrive. When the response is built, `user.department` is already loaded, so no
further queries run.

- **`LEFT OUTER`**, not `INNER`: users with no department are still returned, with
  `department = null`.
- **Why `joinedload` and not `selectinload`:** this is a **many-to-one** link, so the JOIN
  adds columns, not rows. Each user is still exactly one row, and `LIMIT`/`OFFSET` keep
  working. `selectinload` would run a second query
  (`SELECT ... FROM departments WHERE id IN (...)`), which gives a fixed 4 queries
  instead of 3. `selectinload` is the better choice for the other direction
  (`department.users`, one-to-many). There a JOIN would repeat the department on every
  user row and break `LIMIT`.
- The eager load is set **on the queries that need it**, not on the model. The model keeps
  the default lazy loading, so code that never looks at departments doesn't pay for the
  JOIN, and the N+1 fix is visible right where the list query is written.

### How it stays fixed

`tests/test_relations.py` counts the SQL statements of real requests:

- `test_users_list_uses_a_fixed_number_of_queries`: 1 user and 30 users both take exactly
  3 queries, and no separate `SELECT departments...` query is sent.
- `test_single_user_is_one_query_with_its_department`: `GET /users/{id}` takes 2.
- `test_department_list_is_one_query_however_many_departments`: 1 and 21 departments both
  take 2 queries, with exactly one `GROUP BY`.

These tests were checked against the bug: with the eager load switched off, the two
users tests fail (the query count grows with the users again), and with it on they pass.
