"""Add a dashboard position to chatbots

Existing chatbots are numbered per owner, newest first, so every owner
starts from the order of creation.

Revision ID: c8e4a2f6b1d3
Revises: a4c7e2b9d815
Create Date: 2026-11-18 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c8e4a2f6b1d3'
down_revision = 'a4c7e2b9d815'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'chatbot',
        sa.Column(
            'position',
            sa.Integer(),
            nullable=False,
            server_default=sa.text('0'),
        ),
    )
    op.execute(
        """
        UPDATE chatbot
        SET position = ranked.position
        FROM (
            SELECT id,
                   ROW_NUMBER() OVER (
                       PARTITION BY owner_id ORDER BY created_at DESC
                   ) - 1 AS position
            FROM chatbot
        ) AS ranked
        WHERE chatbot.id = ranked.id
        """
    )


def downgrade():
    op.drop_column('chatbot', 'position')
