"""url last successful fetch

libraryurl.last_fetched_at now holds the date of the last successful fetch.
Failed fetches used to overwrite it with the date of the failed attempt, so
reset failed entries to the fetch date of the pages they kept, or NULL when
they never fetched any. The attempt dates are not restored on downgrade.

Revision ID: b6d2e8f4a1c3
Revises: 7c2e9b4f1a65
Create Date: 2026-10-09

"""
from alembic import op

# revision identifiers, used by Alembic.
revision = 'b6d2e8f4a1c3'
down_revision = '7c2e9b4f1a65'
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """
        UPDATE libraryurl
        SET last_fetched_at = (
            SELECT MAX(libraryurlpage.last_fetched_at)
            FROM libraryurlpage
            WHERE libraryurlpage.library_url_id = libraryurl.id
        )
        WHERE fetch_status = 'failed'
        """
    )


def downgrade():
    pass
