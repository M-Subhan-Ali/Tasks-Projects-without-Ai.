# The partial unique index from migration 0005, tested by hand

## The rule

An email must be unique among **active** users only. A soft-deleted user (`is_deleted = true`) keeps its row, but its email can be used again.
A normal `UNIQUE(email)` can't express that, because it covers every row. A **partial** index only covers the rows that match its `WHERE`.

## The exact SQL from migration 0005

Our app runs on both databases (SQLite locally and in tests, PostgreSQL in Docker), so 0005 runs a slightly different statement on each.

**PostgreSQL** (Docker):

```sql
-- 1. drop the old UNIQUE(email). 0001 didn't name it, so PostgreSQL called it users_email_key
ALTER TABLE users DROP CONSTRAINT users_email_key;

-- 2. the partial unique index
CREATE UNIQUE INDEX uq_users_email_active ON users (email) WHERE is_deleted = false;
```

**SQLite** (local `users.db`, tests):

```sql
-- 1. SQLite can't drop a constraint: Alembic batch mode copies the table
--    without UNIQUE(email) (CREATE TABLE _alembic_tmp_users ...; INSERT ... SELECT;
--    DROP TABLE users; ALTER TABLE _alembic_tmp_users RENAME TO users)

-- 2. the partial unique index (SQLite stores booleans as 0/1)
CREATE UNIQUE INDEX uq_users_email_active ON users (email) WHERE is_deleted = 0;
```

Checked against the real database: `SELECT sql FROM sqlite_master WHERE name = 'uq_users_email_active'` on `users.db` returns exactly
`CREATE UNIQUE INDEX uq_users_email_active ON users (email) WHERE is_deleted = 0`.

## The test scripts

- `sql/partial_index_sqlite.sql` uses a throwaway in-memory database, so `users.db` is not touched:
  `sqlite3 :memory: < sql/partial_index_sqlite.sql`
- `sql/partial_index_postgres.sql` uses a TEMP table inside a transaction that ends with `ROLLBACK`, so the real `users` table is not touched. From `user-management/`:
  `docker compose up -d db`, then
  `docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < backend/sql/partial_index_postgres.sql`

## Results

### SQLite 3.50.4: run on 2026-12-02

| # | Test | Expected | Result |
|---|---|---|---|
| 1 | two **active** users, same email | 2nd INSERT refused | `Runtime error: UNIQUE constraint failed: users.email` ✅ |
| 2 | one **active** + one **deleted**, same email | both allowed | both `OK` ✅ |
| 3 | two **deleted**, same email | both allowed | both `OK` ✅ |
| 4 | *(extra)* restore a deleted user whose email is active again | refused | `UNIQUE constraint failed: users.email` ✅ |
| 5 | *(extra)* `ALI@example.com` next to `ali@example.com` | allowed: the index compares exact text | `OK`. That's why the API lower-cases every email before saving it (`schemas._normalize_email`) |
| 6 | *(extra)* `EXPLAIN QUERY PLAN SELECT id FROM users WHERE email = ? AND is_deleted = 0` | uses the index | `SEARCH users USING COVERING INDEX uq_users_email_active (email=?)` ✅ |

Final table:

```
(1, 'ali@example.com',  0)
(2, 'sara@example.com', 1)
(3, 'sara@example.com', 0)
(4, 'omar@example.com', 1)
(5, 'omar@example.com', 1)
(6, 'ALI@example.com',  0)
```

Note: this run used Python's built-in `sqlite3` module, which is the same SQLite engine (3.50.4), because the `sqlite3` command-line tool isn't installed on this machine.

### PostgreSQL 16 (psql)

Not run yet: the Docker `db` container was stopped. Run the command above and fill in this table. Expected output:

| # | Test | Expected psql output |
|---|---|---|
| 1 | two active, same email | `ERROR:  duplicate key value violates unique constraint "uq_users_email_active"` / `DETAIL:  Key (email)=(ali@example.com) already exists.` |
| 2 | one active + one deleted | `INSERT 0 1` twice |
| 3 | two deleted | `INSERT 0 1` twice |
| 4 | restore a deleted user | `ERROR:  duplicate key value violates unique constraint "uq_users_email_active"` |
| 5 | different case | `INSERT 0 1` |
| last | `pg_indexes` | `CREATE UNIQUE INDEX uq_users_email_active ON public.users USING btree (email) WHERE (is_deleted = false)` |

## Why a partial index, and not a check in Python only

`user_repository.email_exists()` checks first and gives a clean 409. But two requests at the same moment can both pass that check. The index is the final guard: the second INSERT fails, and `user_service` turns that `IntegrityError` into the same 409.
