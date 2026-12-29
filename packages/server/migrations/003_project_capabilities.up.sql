CREATE TABLE IF NOT EXISTS project_capabilities (
    id uuid PRIMARY KEY, project_id uuid REFERENCES projects(id),
    scope varchar(20) NOT NULL, repo varchar(256) NOT NULL, gate_id uuid NOT NULL REFERENCES gates(id),
    issue_id varchar(24) NOT NULL, evidence jsonb NOT NULL,
    approved_by uuid NOT NULL REFERENCES users(id), revoked_by uuid REFERENCES users(id),
    revoked_at timestamptz, created_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_capability_project_scope ON project_capabilities(project_id, scope);
