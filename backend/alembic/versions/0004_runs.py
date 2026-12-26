"""The logbook: one row per step of a document's processing, so it can continue after a failure.

Revision ID: 0004_runs
Revises: 0003_version_closed_by
Create Date: 2026-12-24

docs/failure-modes/runs.md, ADR-0012.
"""

import re
from collections.abc import Sequence

from alembic import op

revision: str = "0004_runs"
down_revision: str | None = "0003_version_closed_by"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "app_user"
TENANT_TABLES = ["runs", "run_steps"]


def _run_all(sql: str) -> None:
    """Run a script one statement at a time (see 0001 for the ';' rule)."""
    for statement in re.split(r";[ \t]*\n", sql):
        if statement.strip():
            op.execute(statement)


def upgrade() -> None:
    _run_all("""
        CREATE TABLE runs (
            id            uuid PRIMARY KEY,
            workspace_id  uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            version_id    uuid NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
            created_at    timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_runs_version_id UNIQUE (version_id)
        );
        CREATE INDEX ix_runs_workspace ON runs (workspace_id);

        CREATE TABLE run_steps (
            id            uuid PRIMARY KEY,
            workspace_id  uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            run_id        uuid NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
            step          varchar(50) NOT NULL,
            attempt       integer NOT NULL,
            status        varchar(20) NOT NULL,
            fingerprint   varchar(64),
            output        jsonb,
            summary       jsonb NOT NULL DEFAULT '{}'::jsonb,
            error_kind    varchar(20),
            error         text,
            started_at    timestamptz NOT NULL DEFAULT now(),
            finished_at   timestamptz,
            CONSTRAINT uq_run_steps_attempt UNIQUE (run_id, step, attempt),
            CONSTRAINT ck_run_steps_status
                CHECK (status IN ('running', 'done', 'degraded', 'failed', 'interrupted')),
            CONSTRAINT ck_run_steps_error_kind
                CHECK (error_kind IN ('temporary', 'permanent')),
            CONSTRAINT ck_run_steps_finished
                CHECK ((status = 'running') = (finished_at IS NULL))
        );
        CREATE INDEX ix_run_steps_workspace ON run_steps (workspace_id);
    """)
    for table in TENANT_TABLES:
        _run_all(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY {table}_select ON {table} FOR SELECT
                USING (workspace_id = app_current_workspace_id());
            CREATE POLICY {table}_insert ON {table} FOR INSERT
                WITH CHECK (workspace_id = app_current_workspace_id());
            CREATE POLICY {table}_update ON {table} FOR UPDATE
                USING (workspace_id = app_current_workspace_id())
                WITH CHECK (workspace_id = app_current_workspace_id());
            CREATE POLICY {table}_delete ON {table} FOR DELETE
                USING (workspace_id = app_current_workspace_id());
            GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {APP_ROLE};
        """)

    # Finding stalled documents needs one look across workspaces. The function runs as the owner
    # and returns ids only. The policy lets the owner read this table where it isn't a superuser
    # (Cloud SQL): FORCE applies RLS to owners too.
    _run_all(f"""
        CREATE INDEX ix_document_versions_unfinished ON document_versions (pipeline_lease_until)
            WHERE status = 'draft'
              AND pipeline_status IN ('queued', 'parsing', 'tagging', 'embedding');
        CREATE POLICY document_versions_owner_select ON document_versions FOR SELECT
            TO CURRENT_USER USING (true);
        CREATE FUNCTION app_stalled_versions(p_limit integer)
            RETURNS TABLE (workspace_id uuid, version_id uuid)
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, public AS
            $$ SELECT v.workspace_id, v.id FROM public.document_versions v
               WHERE v.status = 'draft'
                 AND v.pipeline_status IN ('queued', 'parsing', 'tagging', 'embedding')
                 AND (v.pipeline_lease_until IS NULL OR v.pipeline_lease_until < now())
               ORDER BY v.pipeline_lease_until NULLS FIRST
               LIMIT least(p_limit, 500) $$;
        REVOKE ALL ON FUNCTION app_stalled_versions(integer) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION app_stalled_versions(integer) TO {APP_ROLE};
    """)


def downgrade() -> None:
    _run_all("""
        DROP FUNCTION IF EXISTS app_stalled_versions(integer);
        DROP POLICY IF EXISTS document_versions_owner_select ON document_versions;
        DROP INDEX IF EXISTS ix_document_versions_unfinished;
        DROP TABLE IF EXISTS run_steps;
        DROP TABLE IF EXISTS runs;
    """)
