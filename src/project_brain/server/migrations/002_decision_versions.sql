-- Each change to a decision gets the next version number for its topic. A
-- clash has no number: it was made offline, and someone else changed the topic
-- first.

ALTER TABLE entries ADD COLUMN version INTEGER;

ALTER TABLE entries ADD COLUMN proposed INTEGER NOT NULL DEFAULT 0;

-- Version 1 treated the newest decision as the current one, so number them by
-- time to keep it current.
UPDATE entries SET version = numbered.version
FROM (
    SELECT seq, row_number() OVER (
        PARTITION BY project_id, topic ORDER BY created_at, seq
    ) AS version
    FROM entries WHERE kind = 'decision'
) AS numbered
WHERE numbered.seq = entries.seq;

-- The database itself refuses a second entry with the same version.
CREATE UNIQUE INDEX decision_versions ON entries (project_id, topic, version);
