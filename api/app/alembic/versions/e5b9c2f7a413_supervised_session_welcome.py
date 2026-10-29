"""Add welcome settings to supervised sessions

Existing sessions keep using their chatbot's suggestions and opening
question: prompt_suggestions stays NULL and the source defaults to chatbot.

Revision ID: e5b9c2f7a413
Revises: d4e7a1c9b2f6
Create Date: 2026-10-29 17:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e5b9c2f7a413'
down_revision = 'd4e7a1c9b2f6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'supervisedsession',
        sa.Column('prompt_suggestions', sa.String(), nullable=True),
    )
    op.add_column(
        'supervisedsession',
        sa.Column(
            'opening_question_source',
            sa.String(),
            nullable=False,
            server_default='chatbot',
        ),
    )
    op.add_column(
        'supervisedsession',
        sa.Column('opening_question', sa.String(), nullable=True),
    )


def downgrade():
    op.drop_column('supervisedsession', 'opening_question')
    op.drop_column('supervisedsession', 'opening_question_source')
    op.drop_column('supervisedsession', 'prompt_suggestions')
