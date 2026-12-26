-- Migration 001 (DOWN): Rollback test_analysis_policies table
DROP INDEX IF EXISTS idx_test_policy_scope;
DROP TABLE IF EXISTS test_analysis_policies;
