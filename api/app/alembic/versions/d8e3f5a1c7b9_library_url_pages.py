"""library url pages

Library web pages are now fetched through Firecrawl, optionally as a
crawl of the same-site pages below them. Adds the crawl settings and the
fetch state to libraryurl, and the libraryurlpage table holding one row
per fetched page.

Existing rows become single-page entries in the pending state; the next
synchronization of a chatbot using them fetches them again. Their earlier
fetched copies (raw HTML under the pool's urls/ prefix) are not read any
more and are left in object storage.

Revision ID: d8e3f5a1c7b9
Revises: c4a7f81b2e35
Create Date: 2026-09-30

"""
import sqlalchemy as sa
import sqlmodel.sql.sqltypes
from alembic import op

# revision identifiers, used by Alembic.
revision = 'd8e3f5a1c7b9'
down_revision = 'c4a7f81b2e35'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'libraryurl',
        sa.Column('crawl_depth', sa.Integer(), nullable=False, server_default='0'),
    )
    op.add_column(
        'libraryurl',
        sa.Column('max_pages', sa.Integer(), nullable=False, server_default='1'),
    )
    op.add_column(
        'libraryurl',
        sa.Column(
            'fetch_status',
            sqlmodel.sql.sqltypes.AutoString(),
            nullable=False,
            server_default='pending',
        ),
    )
    op.add_column(
        'libraryurl',
        sa.Column('failure_reason', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    )
    op.add_column(
        'libraryurl',
        sa.Column('failure_detail', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    )
    op.add_column(
        'libraryurl',
        sa.Column('title', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    )
    op.add_column(
        'libraryurl', sa.Column('last_fetched_at', sa.DateTime(), nullable=True)
    )
    op.add_column(
        'libraryurl', sa.Column('last_changed_at', sa.DateTime(), nullable=True)
    )

    op.create_table(
        'libraryurlpage',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('library_url_id', sa.Uuid(), nullable=False),
        sa.Column('url', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('file_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('title', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('failure_reason', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('failure_detail', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('char_count', sa.Integer(), nullable=False),
        sa.Column('excerpt', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('content_hash', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('last_fetched_at', sa.DateTime(), nullable=False),
        sa.Column('last_changed_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ['library_url_id'], ['libraryurl.id'], ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('library_url_id', 'url', name='uq_libraryurlpage_url'),
    )
    op.create_index(
        op.f('ix_libraryurlpage_library_url_id'),
        'libraryurlpage',
        ['library_url_id'],
        unique=False,
    )


def downgrade():
    op.drop_index(
        op.f('ix_libraryurlpage_library_url_id'), table_name='libraryurlpage'
    )
    op.drop_table('libraryurlpage')
    op.drop_column('libraryurl', 'last_changed_at')
    op.drop_column('libraryurl', 'last_fetched_at')
    op.drop_column('libraryurl', 'title')
    op.drop_column('libraryurl', 'failure_detail')
    op.drop_column('libraryurl', 'failure_reason')
    op.drop_column('libraryurl', 'fetch_status')
    op.drop_column('libraryurl', 'max_pages')
    op.drop_column('libraryurl', 'crawl_depth')
