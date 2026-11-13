"""Add knowledge_only to uploadedfile

Revision ID: e3a9c5f1b7d4
Revises: b6d2e8f4a1c3
Create Date: 2026-10-12 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e3a9c5f1b7d4'
down_revision = 'b6d2e8f4a1c3'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'uploadedfile',
        sa.Column(
            'knowledge_only',
            sa.Boolean(),
            nullable=False,
            server_default=sa.text('false'),
        ),
    )


def downgrade():
    op.drop_column('uploadedfile', 'knowledge_only')
