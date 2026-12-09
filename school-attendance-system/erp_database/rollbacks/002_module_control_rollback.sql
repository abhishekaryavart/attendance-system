-- ============================================================================
-- Rollback for ERP Migration 002: Module Control, Feature Flags & Subscriptions
-- WARNING: Destructive — drops Phase A Control tables in reverse order.
-- ============================================================================

DROP TABLE IF EXISTS school_subscriptions CASCADE;
DROP TABLE IF EXISTS school_features CASCADE;
DROP TABLE IF EXISTS school_modules CASCADE;
DROP TABLE IF EXISTS features CASCADE;
DROP TABLE IF EXISTS modules CASCADE;
