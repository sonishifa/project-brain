-- Let a fresh agent's brief be built without reading every entry.

-- The newest note of each session.
CREATE INDEX progress_by_session ON entries (project_id, session_id, created_at, seq)
WHERE kind = 'progress';

-- Decisions made offline that clashed. There are few, among many decisions.
CREATE INDEX unnumbered_decisions ON entries (project_id, topic, seq)
WHERE kind = 'decision' AND version IS NULL;
