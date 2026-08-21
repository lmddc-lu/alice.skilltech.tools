"""Default persona type to assistant

Revision ID: c9e4b7a1f206
Revises: b2d5f8c1a3e7
Create Date: 2026-08-19 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c9e4b7a1f206'
down_revision = 'b2d5f8c1a3e7'
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column('chatbot', 'personaType', server_default='assistant')


def downgrade():
    op.alter_column('chatbot', 'personaType', server_default='teacher')
