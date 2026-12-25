-- One row per email code the gateway actually sent. The send caps count these rows.
CREATE TABLE IF NOT EXISTS _email_sends (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  address TEXT NOT NULL,
  client_ip TEXT NOT NULL,
  sent_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS _email_sends_address_sent ON _email_sends (address, sent_at);
CREATE INDEX IF NOT EXISTS _email_sends_ip_sent ON _email_sends (client_ip, sent_at);
CREATE INDEX IF NOT EXISTS _email_sends_sent ON _email_sends (sent_at);
