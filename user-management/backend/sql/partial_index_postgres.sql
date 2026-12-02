-- Partial unique index from migration 0005, tested by hand on PostgreSQL.
-- Run (from user-management/, with `docker compose up -d db` running):
--   docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < backend/sql/partial_index_postgres.sql
-- Everything happens on a TEMP table inside a transaction that is rolled back:
-- the real users table is not touched.

\set ON_ERROR_STOP off
BEGIN;

-- pg_temp. = this session's private temp table, not the real "users".
CREATE TEMP TABLE users (
    id         SERIAL PRIMARY KEY,
    email      VARCHAR(100) NOT NULL,
    is_deleted BOOLEAN NOT NULL DEFAULT false
);

-- The exact statement migration 0005 runs on PostgreSQL:
CREATE UNIQUE INDEX uq_users_email_active ON pg_temp.users (email) WHERE is_deleted = false;

-- A failed statement aborts a PostgreSQL transaction; a SAVEPOINT before each
-- test lets the next test run after an expected failure.

-- Test 1: two ACTIVE users with the same email -> 2nd INSERT must fail
SAVEPOINT t1;
INSERT INTO pg_temp.users (email, is_deleted) VALUES ('ali@example.com', false);
INSERT INTO pg_temp.users (email, is_deleted) VALUES ('ali@example.com', false);
ROLLBACK TO SAVEPOINT t1;
INSERT INTO pg_temp.users (email, is_deleted) VALUES ('ali@example.com', false);

-- Test 2: one ACTIVE and one DELETED with the same email -> both allowed
INSERT INTO pg_temp.users (email, is_deleted) VALUES ('sara@example.com', true);
INSERT INTO pg_temp.users (email, is_deleted) VALUES ('sara@example.com', false);

-- Test 3: two DELETED users with the same email -> both allowed
INSERT INTO pg_temp.users (email, is_deleted) VALUES ('omar@example.com', true);
INSERT INTO pg_temp.users (email, is_deleted) VALUES ('omar@example.com', true);

-- Test 4: restoring a deleted user whose email is active again -> must fail
SAVEPOINT t4;
UPDATE pg_temp.users SET is_deleted = false WHERE email = 'sara@example.com' AND is_deleted = true;
ROLLBACK TO SAVEPOINT t4;

-- Test 5: case matters (the API lower-cases emails before saving)
INSERT INTO pg_temp.users (email, is_deleted) VALUES ('ALI@example.com', false);

SELECT id, email, is_deleted FROM pg_temp.users ORDER BY id;

-- The real index, as PostgreSQL stores it:
SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_users_email_active' AND schemaname = 'public';

ROLLBACK;
