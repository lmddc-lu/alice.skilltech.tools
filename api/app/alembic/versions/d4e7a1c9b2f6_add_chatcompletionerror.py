"""Add chatcompletionerror

Failed chat completions, recorded for the admin panel. Metadata only, the
conversation is never stored. Rows go with their chatbot.

Revision ID: d4e7a1c9b2f6
Revises: a3d8e2f6c1b9
Create Date: 2026-10-22 10:00:00.000000

"""
import sqlalchemy as sa
import sqlmodel.sql.sqltypes
from alembic import op


# revision identifiers, used by Alembic.
revision = 'd4e7a1c9b2f6'
down_revision = 'a3d8e2f6c1b9'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'chatcompletionerror',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('chatbot_id', sa.Uuid(), nullable=False),
        sa.Column('endpoint', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('error_kind', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('status_code', sa.Integer(), nullable=True),
        sa.Column(
            'exception_type',
            sqlmodel.sql.sqltypes.AutoString(length=128),
            nullable=False,
        ),
        sa.Column('message', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('duration_ms', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['chatbot_id'], ['chatbot.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        op.f('ix_chatcompletionerror_created_at'),
        'chatcompletionerror',
        ['created_at'],
        unique=False,
    )
    op.create_index(
        op.f('ix_chatcompletionerror_chatbot_id'),
        'chatcompletionerror',
        ['chatbot_id'],
        unique=False,
    )


def downgrade():
    op.drop_index(
        op.f('ix_chatcompletionerror_chatbot_id'), table_name='chatcompletionerror'
    )
    op.drop_index(
        op.f('ix_chatcompletionerror_created_at'), table_name='chatcompletionerror'
    )
    op.drop_table('chatcompletionerror')
