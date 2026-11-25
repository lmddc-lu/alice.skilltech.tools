"""Add opening_question to chatbot

Revision ID: f8b2d6a4c9e1
Revises: e3a9c5f1b7d4
Create Date: 2026-10-12 15:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f8b2d6a4c9e1'
down_revision = 'e3a9c5f1b7d4'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'chatbot',
        sa.Column('opening_question', sa.String(), nullable=True),
    )


def downgrade():
    op.drop_column('chatbot', 'opening_question')
