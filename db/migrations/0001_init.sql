-- TraceLab initial schema.
-- Target: PostgreSQL 14+ (works on Supabase, Neon, RDS, local docker).
-- Idempotent: safe to run more than once.

CREATE TABLE IF NOT EXISTS traces (
  id            TEXT PRIMARY KEY,
  project_id    TEXT        NOT NULL,
  name          TEXT        NOT NULL,
  timestamp     TIMESTAMPTZ NOT NULL,
  session_id    TEXT,
  user_id       TEXT,
  tags          TEXT[]      NOT NULL DEFAULT '{}',
  metadata      JSONB,
  input         JSONB,
  output        JSONB,
  release       TEXT,
  environment   TEXT,
  bookmarked    BOOLEAN     NOT NULL DEFAULT FALSE,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS traces_project_time_idx
  ON traces (project_id, timestamp DESC, id DESC);
CREATE INDEX IF NOT EXISTS traces_session_idx
  ON traces (project_id, session_id) WHERE session_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS spans (
  id          TEXT PRIMARY KEY,
  trace_id    TEXT        NOT NULL REFERENCES traces (id) ON DELETE CASCADE,
  parent_id   TEXT,
  name        TEXT        NOT NULL,
  type        TEXT        NOT NULL,
  start_time  TIMESTAMPTZ NOT NULL,
  end_time    TIMESTAMPTZ,
  duration_ms DOUBLE PRECISION,
  status      TEXT        NOT NULL DEFAULT 'unset',
  level       INTEGER     NOT NULL DEFAULT 0,
  model       TEXT,
  provider    TEXT,
  input       JSONB,
  output      JSONB,
  usage       JSONB,
  cost_usd    DOUBLE PRECISION,
  attributes  JSONB,
  error       JSONB
);

CREATE INDEX IF NOT EXISTS spans_trace_idx ON spans (trace_id);
CREATE INDEX IF NOT EXISTS spans_model_idx ON spans (model) WHERE model IS NOT NULL;

CREATE TABLE IF NOT EXISTS scores (
  id           TEXT PRIMARY KEY,
  project_id   TEXT        NOT NULL,
  trace_id     TEXT        NOT NULL,
  span_id      TEXT,
  name         TEXT        NOT NULL,
  value        DOUBLE PRECISION NOT NULL CHECK (value >= 0 AND value <= 1),
  data_type    TEXT        NOT NULL DEFAULT 'numeric',
  comment      TEXT,
  source       TEXT        NOT NULL DEFAULT 'api',
  evaluator_id TEXT,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS scores_trace_idx ON scores (project_id, trace_id);
CREATE INDEX IF NOT EXISTS scores_name_idx  ON scores (project_id, name, created_at DESC);

CREATE TABLE IF NOT EXISTS eval_runs (
  id             TEXT PRIMARY KEY,
  project_id     TEXT        NOT NULL,
  name           TEXT        NOT NULL,
  dataset_id     TEXT        NOT NULL,
  status         TEXT        NOT NULL,
  started_at     TIMESTAMPTZ NOT NULL,
  finished_at    TIMESTAMPTZ,
  pass_threshold DOUBLE PRECISION NOT NULL DEFAULT 0.5,
  results        JSONB       NOT NULL DEFAULT '[]'::jsonb,
  summary        JSONB       NOT NULL DEFAULT '{}'::jsonb,
  metadata       JSONB
);

CREATE INDEX IF NOT EXISTS eval_runs_project_idx
  ON eval_runs (project_id, started_at DESC);
