"""timestamptz columns

SQLModel maps ``datetime`` fields to ``timestamp with time zone`` and
rejects naive values. Every datetime column held naive UTC, so each one is
converted by reading its value as UTC. The downgrade converts back to naive
UTC the same way.

Revision ID: 64735a2feff3
Revises: d7be1a426c71
Create Date: 2026-10-08

"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = '64735a2feff3'
down_revision = 'd7be1a426c71'
branch_labels = None
depends_on = None

COLUMNS = [
    ('chatbot', 'created_at'),
    ('chatbot', 'last_chat_request_at'),
    ('chatbot', 'updated_at'),
    ('chatmessage', 'created_at'),
    ('chatsession', 'created_at'),
    ('chatsession', 'last_message_at'),
    ('datasource', 'last_sync'),
    ('job', 'completed_at'),
    ('job', 'created_at'),
    ('job', 'progress_updated_at'),
    ('job', 'started_at'),
    ('jobevent', 'created_at'),
    ('jobfile', 'created_at'),
    ('jobfile', 'updated_at'),
    ('knowledgebase', 'last_sync'),
    ('libraryurl', 'added_at'),
    ('libraryurl', 'last_changed_at'),
    ('libraryurl', 'last_fetched_at'),
    ('libraryurlpage', 'last_changed_at'),
    ('libraryurlpage', 'last_fetched_at'),
    ('moodlecourse', 'content_last_sync'),
    ('moodlecourse', 'metadata_last_sync'),
    ('moodlecoursechatbotmapping', 'created_at'),
    ('moodleintegration', 'created_at'),
    ('moodleintegration', 'updated_at'),
    ('oauthsession', 'created_at'),
    ('oauthsession', 'expires_at'),
    ('roomflag', 'created_at'),
    ('roomflag', 'dismissed_at'),
    ('roommessage', 'created_at'),
    ('sessionroom', 'bound_at'),
    ('sessionroom', 'closed_at'),
    ('sessionroom', 'created_at'),
    ('sessionroom', 'last_activity_at'),
    ('sessionroom', 'summary_generated_at'),
    ('sessionroom', 'transcript_deleted_at'),
    ('supervisedsession', 'created_at'),
    ('supervisedsession', 'ended_at'),
    ('supervisedsession', 'ends_at'),
    ('uploadedfile', 'processed_date'),
    ('uploadedfile', 'upload_date'),
]


def upgrade():
    for table, column in COLUMNS:
        op.alter_column(
            table,
            column,
            type_=sa.DateTime(timezone=True),
            postgresql_using=f"{column} AT TIME ZONE 'UTC'",
        )


def downgrade():
    for table, column in COLUMNS:
        op.alter_column(
            table,
            column,
            type_=sa.DateTime(timezone=False),
            postgresql_using=f"{column} AT TIME ZONE 'UTC'",
        )
