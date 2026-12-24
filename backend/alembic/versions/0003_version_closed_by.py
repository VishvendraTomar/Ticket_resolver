"""Remember which version closed which, so withdrawing a mistake can undo it.

Revision ID: 0003_version_closed_by
Revises: 0002_knowledge_base
Create Date: 2026-12-25

docs/failure-modes/ingestion.md #19, ADR-0011.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_version_closed_by"
down_revision: str | None = "0002_knowledge_base"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE document_versions
            ADD COLUMN closed_by_version_id uuid
            REFERENCES document_versions(id) ON DELETE SET NULL
    """)
    op.execute("""
        CREATE INDEX ix_document_versions_closed_by
            ON document_versions (closed_by_version_id)
            WHERE closed_by_version_id IS NOT NULL
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE document_versions DROP COLUMN IF EXISTS closed_by_version_id")
