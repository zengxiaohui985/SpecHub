CREATE TABLE IF NOT EXISTS quality_reports (
    gate_id uuid PRIMARY KEY REFERENCES gates(id),
    track_id uuid NOT NULL REFERENCES tracks(id),
    baseline char(64) NOT NULL, snapshot jsonb NOT NULL, summary jsonb NOT NULL,
    decisions jsonb NOT NULL, created_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_quality_track_created ON quality_reports(track_id, created_at);
