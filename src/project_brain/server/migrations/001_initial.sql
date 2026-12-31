-- Applied migrations are never edited. Change the database by adding a new file.

CREATE TABLE migrations (
    number INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE members (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects (id),
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,             -- lower case, so "Asha" and "asha" are one person
    role TEXT NOT NULL CHECK (role IN ('owner', 'member')),
    created_at TEXT NOT NULL,
    UNIQUE (project_id, name_key)
);

CREATE TABLE devices (
    id TEXT PRIMARY KEY,
    member_id TEXT NOT NULL REFERENCES members (id),
    label TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    revoked_at TEXT
);

CREATE TABLE invites (
    code_hash TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects (id),
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    member_id TEXT REFERENCES members (id),     -- set when inviting your own device
    created_by TEXT NOT NULL REFERENCES members (id),
    expires_at TEXT NOT NULL
);

CREATE TABLE entries (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects (id),
    id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('progress', 'decision')),
    topic TEXT,
    body TEXT NOT NULL,                 -- JSON
    agent TEXT NOT NULL,
    session_id TEXT NOT NULL,
    branch TEXT,
    commit_id TEXT,
    replaces TEXT,
    member_id TEXT NOT NULL REFERENCES members (id),
    device_id TEXT NOT NULL REFERENCES devices (id),
    created_at TEXT NOT NULL,           -- corrected
    laptop_created_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    redacted_at TEXT,
    UNIQUE (project_id, id)
);

CREATE INDEX entries_by_time ON entries (project_id, kind, created_at, seq);

CREATE INDEX redacted_entries ON entries (project_id) WHERE redacted_at IS NOT NULL;

CREATE VIRTUAL TABLE entries_search USING fts5 (text, tokenize = 'porter unicode61');
