"""Supervised sessions: session, room, message and flag tables

A supervised session is a teacher-supervised, time-boxed run of one chatbot
with a class. Students join anonymously through rooms; transcripts are stored
redacted and deleted once the end-of-room summary exists; flags carry entity
types and scores only and survive the deletion.

Access codes on sessions and rooms are classroom codes printed on the room
hand-out, short lived and only returned to the owner or an admin. They are
stored in plaintext on purpose so the printable list works at any time; this
differs from chatbot passwords, which stay bcrypt-hashed.

Revision ID: b7c2d9e4f1a8
Revises: e8b3a5c7d129
Create Date: 2026-09-07 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
import sqlmodel.sql.sqltypes


# revision identifiers, used by Alembic.
revision = 'b7c2d9e4f1a8'
down_revision = 'e8b3a5c7d129'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'supervisedsession',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('owner_id', sa.Uuid(), nullable=False),
        sa.Column('chatbot_id', sa.Uuid(), nullable=True),
        sa.Column('chatbot_name', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False),
        sa.Column('title', sqlmodel.sql.sqltypes.AutoString(length=200), nullable=False),
        sa.Column('identification_mode', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('language', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('status', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('access_code', sqlmodel.sql.sqltypes.AutoString(length=64), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('ends_at', sa.DateTime(), nullable=False),
        sa.Column('ended_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['owner_id'], ['user.id'], ),
        sa.ForeignKeyConstraint(['chatbot_id'], ['chatbot.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_supervisedsession_owner_id'), 'supervisedsession', ['owner_id'], unique=False)
    op.create_index(op.f('ix_supervisedsession_chatbot_id'), 'supervisedsession', ['chatbot_id'], unique=False)
    op.create_index(op.f('ix_supervisedsession_status'), 'supervisedsession', ['status'], unique=False)
    op.create_index(op.f('ix_supervisedsession_ends_at'), 'supervisedsession', ['ends_at'], unique=False)

    op.create_table(
        'sessionroom',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('session_id', sa.Uuid(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('name', sqlmodel.sql.sqltypes.AutoString(length=40), nullable=True),
        sa.Column('join_code', sqlmodel.sql.sqltypes.AutoString(length=16), nullable=False),
        sa.Column('access_code', sqlmodel.sql.sqltypes.AutoString(length=64), nullable=True),
        sa.Column('status', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('binding_nonce', sqlmodel.sql.sqltypes.AutoString(length=64), nullable=True),
        sa.Column('bound_at', sa.DateTime(), nullable=True),
        sa.Column('next_seq', sa.Integer(), nullable=False),
        sa.Column('message_count', sa.Integer(), nullable=False),
        sa.Column('last_activity_at', sa.DateTime(), nullable=True),
        sa.Column('flag_count', sa.Integer(), nullable=False),
        sa.Column('max_flag_severity', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('closed_at', sa.DateTime(), nullable=True),
        sa.Column('summary_status', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('summary_text', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('summary_error_code', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('summary_attempts', sa.Integer(), nullable=False),
        sa.Column('summary_generated_at', sa.DateTime(), nullable=True),
        sa.Column('transcript_deleted_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['session_id'], ['supervisedsession.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('session_id', 'position', name='uq_sessionroom_position'),
    )
    op.create_index(op.f('ix_sessionroom_session_id'), 'sessionroom', ['session_id'], unique=False)
    op.create_index(op.f('ix_sessionroom_join_code'), 'sessionroom', ['join_code'], unique=True)

    op.create_table(
        'roommessage',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('room_id', sa.Uuid(), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('role', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('content', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['room_id'], ['sessionroom.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('room_id', 'seq', name='uq_roommessage_room_seq'),
    )
    op.create_index(op.f('ix_roommessage_room_id'), 'roommessage', ['room_id'], unique=False)

    op.create_table(
        'roomflag',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('room_id', sa.Uuid(), nullable=False),
        sa.Column('message_id', sa.Uuid(), nullable=True),
        sa.Column('category', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('severity', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('detector', sqlmodel.sql.sqltypes.AutoString(length=64), nullable=False),
        sa.Column('details', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('dismissed_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['room_id'], ['sessionroom.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['message_id'], ['roommessage.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_roomflag_room_id'), 'roomflag', ['room_id'], unique=False)


def downgrade():
    op.drop_index(op.f('ix_roomflag_room_id'), table_name='roomflag')
    op.drop_table('roomflag')
    op.drop_index(op.f('ix_roommessage_room_id'), table_name='roommessage')
    op.drop_table('roommessage')
    op.drop_index(op.f('ix_sessionroom_join_code'), table_name='sessionroom')
    op.drop_index(op.f('ix_sessionroom_session_id'), table_name='sessionroom')
    op.drop_table('sessionroom')
    op.drop_index(op.f('ix_supervisedsession_ends_at'), table_name='supervisedsession')
    op.drop_index(op.f('ix_supervisedsession_status'), table_name='supervisedsession')
    op.drop_index(op.f('ix_supervisedsession_chatbot_id'), table_name='supervisedsession')
    op.drop_index(op.f('ix_supervisedsession_owner_id'), table_name='supervisedsession')
    op.drop_table('supervisedsession')
