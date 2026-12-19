CREATE TABLE IF NOT EXISTS _platform_apps (
  app_id TEXT PRIMARY KEY,
  origin TEXT NOT NULL UNIQUE,
  providers_json TEXT NOT NULL DEFAULT '["google"]',
  default_user_active INTEGER NOT NULL DEFAULT 0 CHECK (default_user_active IN (0, 1)),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
