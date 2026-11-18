"""Record on each room flag entity whether it was masked

Flags store their detections as a JSON list in ``roomflag.details``. Each
entry now carries ``masked`` (the detection was replaced by a placeholder, or
reached the LLM as typed). Existing entries cannot tell, since the student's
choice was not recorded: they get ``"masked": null``.

Revision ID: f2c8a6d1e9b4
Revises: e5b9c2f7a413
Create Date: 2026-11-16 16:30:00.000000

"""
from alembic import op


# revision identifiers, used by Alembic.
revision = 'f2c8a6d1e9b4'
down_revision = 'e5b9c2f7a413'
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """
        UPDATE roomflag
        SET details = (
            SELECT COALESCE(
                jsonb_agg(entry || '{"masked": null}'::jsonb ORDER BY position),
                '[]'::jsonb
            )::text
            FROM jsonb_array_elements(details::jsonb) WITH ORDINALITY
                AS entries(entry, position)
        )
        """
    )


def downgrade():
    op.execute(
        """
        UPDATE roomflag
        SET details = (
            SELECT COALESCE(
                jsonb_agg(entry - 'masked' ORDER BY position),
                '[]'::jsonb
            )::text
            FROM jsonb_array_elements(details::jsonb) WITH ORDINALITY
                AS entries(entry, position)
        )
        """
    )
