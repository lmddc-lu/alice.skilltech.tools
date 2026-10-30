"""normalize legacy sync errors

Rows written before SyncErrorCode hold free text in last_sync_error
("Job failed", "Max retries (3) reached", "... stalled - you can retry
reindexing", "Sync completed with 1 file failure(s); ..."). Map them to the
closest code so the column only holds SyncErrorCode values. The original
text is not restored on downgrade.

Revision ID: 7c2e9b4f1a65
Revises: 3f8a1c6d2b94
Create Date: 2026-10-09

"""
from alembic import op

# revision identifiers, used by Alembic.
revision = '7c2e9b4f1a65'
down_revision = '3f8a1c6d2b94'
branch_labels = None
depends_on = None

# SyncErrorCode values at the time of this migration
_CODES = "('stalled', 'cancelled', 'failed', 'partial_failure', 'moodle_download_denied')"


def upgrade():
    for table in ('knowledgebase', 'datasource'):
        op.execute(
            f"""
            UPDATE {table}
            SET last_sync_error = CASE
                WHEN last_sync_error = '' THEN NULL
                WHEN last_sync_error ILIKE '%stalled%' THEN 'stalled'
                WHEN last_sync_error ILIKE 'Sync completed with%' THEN 'partial_failure'
                ELSE 'failed'
            END
            WHERE last_sync_error IS NOT NULL
              AND last_sync_error NOT IN {_CODES}
            """
        )


def downgrade():
    pass
