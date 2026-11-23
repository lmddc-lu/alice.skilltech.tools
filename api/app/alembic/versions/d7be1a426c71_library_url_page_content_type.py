"""library url page content type

Adds the Content-Type Firecrawl reported for each fetched page, so the
library can tell a PDF from a web page. Existing rows stay NULL until
their entry is fetched again.

Revision ID: d7be1a426c71
Revises: d8e3f5a1c7b9
Create Date: 2026-09-30

"""
import sqlalchemy as sa
import sqlmodel.sql.sqltypes
from alembic import op

# revision identifiers, used by Alembic.
revision = 'd7be1a426c71'
down_revision = 'd8e3f5a1c7b9'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'libraryurlpage',
        sa.Column('content_type', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    )


def downgrade():
    op.drop_column('libraryurlpage', 'content_type')
