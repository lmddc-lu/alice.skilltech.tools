"""Add a per-chatbot chat header colour

Background of the chat header, ``#rrggbb`` hex. NULL means the chatbot uses
the built-in dark header.

Revision ID: a4c7e2b9d815
Revises: f2c8a6d1e9b4
Create Date: 2026-11-17 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a4c7e2b9d815'
down_revision = 'f2c8a6d1e9b4'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'chatbot',
        sa.Column('header_color', sa.String(length=7), nullable=True),
    )


def downgrade():
    op.drop_column('chatbot', 'header_color')
