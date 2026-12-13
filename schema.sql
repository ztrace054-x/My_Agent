CREATE TABLE IF NOT EXISTS agency_talent_data (
  id integer PRIMARY KEY CHECK (id = 1),
  agency_name text NOT NULL DEFAULT 'Mission',
  records jsonb NOT NULL DEFAULT '[]'::jsonb,
  updated_at timestamptz NOT NULL DEFAULT now()
);