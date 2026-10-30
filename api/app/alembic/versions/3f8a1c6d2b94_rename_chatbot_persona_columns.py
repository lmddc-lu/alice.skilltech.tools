"""rename chatbot persona columns

personaType becomes persona_type, the only camelCase column of the table.
persona becomes custom_persona: it holds the owner's own prompt, used only
when persona_type is custom.

Revision ID: 3f8a1c6d2b94
Revises: 181c96d2a32f
Create Date: 2026-10-09

"""
from alembic import op

# revision identifiers, used by Alembic.
revision = '3f8a1c6d2b94'
down_revision = '181c96d2a32f'
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column('chatbot', 'personaType', new_column_name='persona_type')
    op.alter_column('chatbot', 'persona', new_column_name='custom_persona')


def downgrade():
    op.alter_column('chatbot', 'custom_persona', new_column_name='persona')
    op.alter_column('chatbot', 'persona_type', new_column_name='personaType')
