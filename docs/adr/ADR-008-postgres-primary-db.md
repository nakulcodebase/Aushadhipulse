# ADR-008: PostgreSQL 16 Primary Runtime with Unit-Test-Only SQLite

## Status
Accepted

## Context
SQLite cannot enforce PostgreSQL Row-Level Security (RLS) policies, `pg_advisory_xact_lock`, or `REVOKE UPDATE, DELETE` privilege semantics.

## Decision
PostgreSQL 16 (Neon/Supabase managed serverless PostgreSQL in production) is the sole supported runtime database (`ENVIRONMENT=production` explicitly rejects SQLite). SQLite is restricted strictly to isolated domain unit/contract tests with `BEFORE UPDATE`/`BEFORE DELETE` abort triggers.

## Consequences
- Eliminates dual-database behavioral drift in production while keeping fast isolated unit tests.
