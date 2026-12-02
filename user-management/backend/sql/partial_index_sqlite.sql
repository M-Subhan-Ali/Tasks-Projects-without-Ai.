-- Partial unique index from migration 0005, tested by hand on SQLite.
-- Run:  sqlite3 :memory: < sql/partial_index_sqlite.sql
-- Uses its own table in a throwaway in-memory database: users.db is not touched.

CREATE TABLE users (
    id         INTEGER PRIMARY KEY,
    email      VARCHAR(100) NOT NULL,
    is_deleted BOOLEAN NOT NULL DEFAULT 0
);

-- The exact statement migration 0005 runs on SQLite:
CREATE UNIQUE INDEX uq_users_email_active ON users (email) WHERE is_deleted = 0;

-- Test 1: two ACTIVE users with the same email -> 2nd INSERT must fail
INSERT INTO users (email, is_deleted) VALUES ('ali@example.com', 0);
INSERT INTO users (email, is_deleted) VALUES ('ali@example.com', 0);

-- Test 2: one ACTIVE and one DELETED with the same email -> both allowed
INSERT INTO users (email, is_deleted) VALUES ('sara@example.com', 1);
INSERT INTO users (email, is_deleted) VALUES ('sara@example.com', 0);

-- Test 3: two DELETED users with the same email -> both allowed
INSERT INTO users (email, is_deleted) VALUES ('omar@example.com', 1);
INSERT INTO users (email, is_deleted) VALUES ('omar@example.com', 1);

-- Test 4: restoring a deleted user whose email is active again -> must fail
UPDATE users SET is_deleted = 0 WHERE email = 'sara@example.com' AND is_deleted = 1;

-- Test 5: the index compares bytes, so case matters (the API lower-cases emails first)
INSERT INTO users (email, is_deleted) VALUES ('ALI@example.com', 0);

-- Test 6: the app's lookup can use the index (its WHERE implies the index's WHERE)
EXPLAIN QUERY PLAN SELECT id FROM users WHERE email = 'ali@example.com' AND is_deleted = 0;

SELECT id, email, is_deleted FROM users ORDER BY id;
