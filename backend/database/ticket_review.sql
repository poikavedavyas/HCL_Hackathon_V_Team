CREATE TABLE IF NOT EXISTS incoming_tickets (
    id uuid PRIMARY KEY,
    title text NOT NULL,
    description text NOT NULL,
    embedding vector(384) NOT NULL,
    analysis jsonb NOT NULL,
    created_at timestamptz NOT NULL,
    recommended_at timestamptz,
    feedback text CHECK (feedback IN ('useful', 'incorrect', 'unresolved')),
    feedback_note text NOT NULL DEFAULT '',
    feedback_at timestamptz,
    historical_id text UNIQUE REFERENCES historical_tickets(id),
    resolved_at timestamptz,
    CHECK ((historical_id IS NULL) = (resolved_at IS NULL))
);
