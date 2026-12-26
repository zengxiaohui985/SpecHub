-- Migration 001 (UP): Create test_analysis_policies table for independent Test Analysis Agent
CREATE TABLE IF NOT EXISTS test_analysis_policies (
    id UUID PRIMARY KEY,
    scope_type VARCHAR(16) NOT NULL,
    scope_id UUID NOT NULL,
    track_type VARCHAR(32) NOT NULL,
    policy VARCHAR(16) NOT NULL,
    reason TEXT,
    updated_by UUID REFERENCES users(id),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_test_policy_scope_type UNIQUE (scope_type, scope_id, track_type)
);

CREATE INDEX IF NOT EXISTS idx_test_policy_scope
    ON test_analysis_policies (scope_type, scope_id);
