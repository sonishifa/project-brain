-- The latest state of each copy of the project: which files have changes that
-- aren't in a commit. It is replaced each time, because only the present counts.

CREATE TABLE checkouts (
    project_id TEXT NOT NULL REFERENCES projects (id),
    device_id TEXT NOT NULL REFERENCES devices (id),
    checkout_id TEXT NOT NULL,
    report TEXT NOT NULL,               -- JSON: file names and hashes, never contents
    last_active TEXT NOT NULL,
    PRIMARY KEY (project_id, device_id, checkout_id)
) WITHOUT ROWID;
