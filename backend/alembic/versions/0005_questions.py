"""Questions are kept, with their own logbook, so they can continue after a failure.

Revision ID: 0005_questions
Revises: 0004_runs
Create Date: 2026-12-25

docs/failure-modes/runs.md #14-#26, ADR-0013.
"""

import re
from collections.abc import Sequence

from alembic import op

revision: str = "0005_questions"
down_revision: str | None = "0004_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "app_user"


def _run_all(sql: str) -> None:
    """Run a script one statement at a time (see 0001 for the ';' rule)."""
    for statement in re.split(r";[ \t]*\n", sql):
        if statement.strip():
            op.execute(statement)


def upgrade() -> None:
    _run_all(f"""
        CREATE TABLE questions (
            id            uuid PRIMARY KEY,
            workspace_id  uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            asked_by      uuid REFERENCES users(id) ON DELETE SET NULL,
            asked_on      date NOT NULL,
            input         jsonb,
            status        varchar(20) NOT NULL,
            tries         integer NOT NULL DEFAULT 0,
            held_by       uuid,
            lease_until   timestamptz,
            error         text,
            created_at    timestamptz NOT NULL DEFAULT now(),
            finished_at   timestamptz,
            CONSTRAINT ck_questions_status
                CHECK (status IN ('running', 'paused', 'done', 'failed')),
            CONSTRAINT ck_questions_input
                CHECK (input IS NOT NULL OR status = 'done')
        );
        CREATE INDEX ix_questions_workspace_created ON questions (workspace_id, created_at DESC);
        CREATE INDEX ix_questions_unfinished ON questions (lease_until)
            WHERE status IN ('running', 'paused');
        CREATE INDEX ix_questions_forget ON questions (finished_at)
            WHERE status = 'done' AND input IS NOT NULL;

        ALTER TABLE questions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE questions FORCE ROW LEVEL SECURITY;
        CREATE POLICY questions_select ON questions FOR SELECT
            USING (workspace_id = app_current_workspace_id());
        CREATE POLICY questions_insert ON questions FOR INSERT
            WITH CHECK (workspace_id = app_current_workspace_id());
        CREATE POLICY questions_update ON questions FOR UPDATE
            USING (workspace_id = app_current_workspace_id())
            WITH CHECK (workspace_id = app_current_workspace_id());
        CREATE POLICY questions_delete ON questions FOR DELETE
            USING (workspace_id = app_current_workspace_id());
        GRANT SELECT, INSERT, UPDATE, DELETE ON questions TO {APP_ROLE};

        ALTER TABLE runs ALTER COLUMN version_id DROP NOT NULL;
        ALTER TABLE runs ADD COLUMN question_id uuid REFERENCES questions(id) ON DELETE CASCADE;
        ALTER TABLE runs ADD CONSTRAINT uq_runs_question_id UNIQUE (question_id);
        ALTER TABLE runs ADD CONSTRAINT ck_runs_one_subject
            CHECK (num_nonnulls(version_id, question_id) = 1);
    """)
    # Two looks across workspaces, ids only, for the same reasons as app_stalled_versions (0004).
    _run_all(f"""
        CREATE POLICY questions_owner_select ON questions FOR SELECT TO CURRENT_USER USING (true);
        CREATE FUNCTION app_stalled_questions(p_limit integer)
            RETURNS TABLE (workspace_id uuid, question_id uuid)
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, public AS
            $$ SELECT q.workspace_id, q.id FROM public.questions q
               WHERE q.status IN ('running', 'paused')
                 AND (q.lease_until IS NULL OR q.lease_until < now())
               ORDER BY q.lease_until NULLS FIRST
               LIMIT least(p_limit, 500) $$;
        CREATE FUNCTION app_expired_questions(p_before timestamptz, p_limit integer)
            RETURNS TABLE (workspace_id uuid, question_id uuid)
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, public AS
            $$ SELECT q.workspace_id, q.id FROM public.questions q
               WHERE q.status = 'done' AND q.input IS NOT NULL AND q.finished_at < p_before
               ORDER BY q.finished_at
               LIMIT least(p_limit, 500) $$;
        REVOKE ALL ON FUNCTION app_stalled_questions(integer) FROM PUBLIC;
        REVOKE ALL ON FUNCTION app_expired_questions(timestamptz, integer) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION app_stalled_questions(integer) TO {APP_ROLE};
        GRANT EXECUTE ON FUNCTION app_expired_questions(timestamptz, integer) TO {APP_ROLE};
    """)


def downgrade() -> None:
    _run_all("""
        DROP FUNCTION IF EXISTS app_expired_questions(timestamptz, integer);
        DROP FUNCTION IF EXISTS app_stalled_questions(integer);
        ALTER TABLE runs DROP CONSTRAINT IF EXISTS ck_runs_one_subject;
        DELETE FROM runs WHERE version_id IS NULL;
        ALTER TABLE runs DROP COLUMN IF EXISTS question_id;
        ALTER TABLE runs ALTER COLUMN version_id SET NOT NULL;
        DROP TABLE IF EXISTS questions;
    """)
