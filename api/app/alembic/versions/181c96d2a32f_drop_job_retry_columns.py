"""drop job retry columns

Jobs are never retried automatically, and the admin retry endpoint that
bumped retry_count is gone, so retry_count and max_retries held no
meaningful data. The downgrade restores both with their former defaults.

Revision ID: 181c96d2a32f
Revises: 64735a2feff3
Create Date: 2026-10-08

"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = '181c96d2a32f'
down_revision = '64735a2feff3'
branch_labels = None
depends_on = None


def upgrade():
    op.drop_column('job', 'retry_count')
    op.drop_column('job', 'max_retries')


def downgrade():
    op.add_column(
        'job',
        sa.Column('max_retries', sa.Integer(), nullable=False, server_default='3'),
    )
    op.add_column(
        'job',
        sa.Column('retry_count', sa.Integer(), nullable=False, server_default='0'),
    )
