"""Unique generated access codes for supervised sessions

Students now enter every session through one join page and type a code: the
room's own code in named sessions, the session code in open ones. Codes are
therefore always generated and unique across sessions and rooms.

Existing rows are rewritten to that rule: named sessions get a fresh code on
every room and none on the session, open sessions get a fresh session code and
none on their rooms. Codes chosen by teachers are replaced, since they cannot
be guaranteed unique.

Revision ID: a3d8e2f6c1b9
Revises: f8b2d6a4c9e1
Create Date: 2026-10-13 10:00:00.000000

"""
import secrets

from alembic import op
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision = 'a3d8e2f6c1b9'
down_revision = 'f8b2d6a4c9e1'
branch_labels = None
depends_on = None

# Same alphabet and length as supervised_service.generate_access_code, copied
# so the migration does not depend on application code.
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_LENGTH = 6


def _new_code(taken: set[str]) -> str:
    while True:
        code = "".join(secrets.choice(_ALPHABET) for _ in range(_LENGTH))
        if code not in taken:
            taken.add(code)
            return code


def upgrade():
    connection = op.get_bind()
    taken: set[str] = set()

    sessions = connection.execute(
        text("SELECT id, identification_mode FROM supervisedsession")
    ).fetchall()
    for session in sessions:
        if session.identification_mode == "named":
            connection.execute(
                text("UPDATE supervisedsession SET access_code = NULL WHERE id = :id"),
                {"id": session.id},
            )
            rooms = connection.execute(
                text("SELECT id FROM sessionroom WHERE session_id = :id"),
                {"id": session.id},
            ).fetchall()
            for room in rooms:
                connection.execute(
                    text("UPDATE sessionroom SET access_code = :code WHERE id = :id"),
                    {"code": _new_code(taken), "id": room.id},
                )
        else:
            connection.execute(
                text("UPDATE supervisedsession SET access_code = :code WHERE id = :id"),
                {"code": _new_code(taken), "id": session.id},
            )
            connection.execute(
                text(
                    "UPDATE sessionroom SET access_code = NULL "
                    "WHERE session_id = :id"
                ),
                {"id": session.id},
            )

    op.create_index(
        op.f('ix_supervisedsession_access_code'),
        'supervisedsession',
        ['access_code'],
        unique=True,
    )
    op.create_index(
        op.f('ix_sessionroom_access_code'),
        'sessionroom',
        ['access_code'],
        unique=True,
    )


def downgrade():
    op.drop_index(op.f('ix_sessionroom_access_code'), table_name='sessionroom')
    op.drop_index(
        op.f('ix_supervisedsession_access_code'), table_name='supervisedsession'
    )
