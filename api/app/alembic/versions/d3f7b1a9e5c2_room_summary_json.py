"""Store room summaries as structured JSON

Room summaries come from the pipeline's structured output as a RoomSummary
JSON object, stored in ``sessionroom.summary``. The Markdown ``summary_text``
column is dropped with its content: those summaries cannot be regenerated
(the transcripts are deleted once summarised), and only test sessions had
them.

Revision ID: d3f7b1a9e5c2
Revises: c8e4a2f6b1d3
Create Date: 2026-11-18 16:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision = 'd3f7b1a9e5c2'
down_revision = 'c8e4a2f6b1d3'
branch_labels = None
depends_on = None


def upgrade():
    op.drop_column('sessionroom', 'summary_text')
    op.add_column(
        'sessionroom',
        sa.Column('summary', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    )


def downgrade():
    op.drop_column('sessionroom', 'summary')
    op.add_column(
        'sessionroom',
        sa.Column('summary_text', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    )
