-- Runs after the seed (initdb scripts execute in filename order) so the
-- GRANT SELECT ON ALL TABLES catches the demo tables. Mirrors the role the
-- server should use in prod: see ADR-003 (read-only enforced in two layers).
CREATE ROLE mcp_readonly LOGIN PASSWORD 'mcp_readonly';
GRANT CONNECT ON DATABASE demo TO mcp_readonly;
GRANT USAGE ON SCHEMA public TO mcp_readonly;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO mcp_readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO mcp_readonly;
ALTER ROLE mcp_readonly SET default_transaction_read_only = on;
ALTER ROLE mcp_readonly SET statement_timeout = '10s';
