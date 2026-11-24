"""Store prompt suggestions and opening questions per interface language

``prompt_suggestions`` turns from a JSON list into a JSON object of lists
keyed by interface language, and ``opening_question`` from plain text into
a JSON object of questions keyed the same way, on chatbots and supervised
sessions. Existing values are copied to every language, so users see the
same suggestions and opening question as before until the owner edits a
language. An empty list becomes an empty object; NULL stays NULL.

The downgrade keeps the first language that has a value, in the order
fr, en, de, lb, and drops the others.

Revision ID: f2a6c8e1d4b7
Revises: d3f7b1a9e5c2
Create Date: 2026-11-20 12:00:00.000000

"""
from alembic import op


# revision identifiers, used by Alembic.
revision = 'f2a6c8e1d4b7'
down_revision = 'd3f7b1a9e5c2'
branch_labels = None
depends_on = None

TABLES = ('chatbot', 'supervisedsession')


def upgrade():
    for table in TABLES:
        op.execute(
            f"""
            UPDATE {table}
            SET prompt_suggestions = CASE
                WHEN jsonb_array_length(prompt_suggestions::jsonb) = 0 THEN '{{}}'
                ELSE jsonb_build_object(
                    'fr', prompt_suggestions::jsonb,
                    'en', prompt_suggestions::jsonb,
                    'de', prompt_suggestions::jsonb,
                    'lb', prompt_suggestions::jsonb
                )::text
            END
            WHERE prompt_suggestions IS NOT NULL
            """
        )
        op.execute(
            f"""
            UPDATE {table}
            SET opening_question = jsonb_build_object(
                'fr', opening_question,
                'en', opening_question,
                'de', opening_question,
                'lb', opening_question
            )::text
            WHERE opening_question IS NOT NULL
            """
        )


def downgrade():
    for table in TABLES:
        op.execute(
            f"""
            UPDATE {table}
            SET prompt_suggestions = COALESCE(
                prompt_suggestions::jsonb -> 'fr',
                prompt_suggestions::jsonb -> 'en',
                prompt_suggestions::jsonb -> 'de',
                prompt_suggestions::jsonb -> 'lb',
                '[]'::jsonb
            )::text
            WHERE prompt_suggestions IS NOT NULL
            """
        )
        op.execute(
            f"""
            UPDATE {table}
            SET opening_question = COALESCE(
                opening_question::jsonb ->> 'fr',
                opening_question::jsonb ->> 'en',
                opening_question::jsonb ->> 'de',
                opening_question::jsonb ->> 'lb'
            )
            WHERE opening_question IS NOT NULL
            """
        )
