"""user file library

Consolidates every user's FILE datasources into a single per-user pool
("Library files") and drops the denormalized chatbot.datasource_types
column (source types are now computed from knowledge-base links).

Files keep their storage_path, so no S3 object moves. Knowledge-base
links to the merged datasources are rewritten onto the pool, with their
selections unioned when a knowledge base linked several FILE datasources.

Revision ID: d7e5f2c8a914
Revises: c9e4b7a1f206
Create Date: 2026-08-25

"""
import json

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = 'd7e5f2c8a914'
down_revision = 'c9e4b7a1f206'
branch_labels = None
depends_on = None

# SourceType.FILE wire value (app.models.enums)
FILE_SOURCE_TYPE = 3
POOL_NAME = 'Library files'


def _parse_selection(selection: str | None) -> list[str]:
    if not selection:
        return []
    try:
        parsed = json.loads(selection)
        return parsed if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        return []


def _merge_selections(existing: list[str], extra: list[str]) -> str:
    merged = list(existing)
    for entry in extra:
        if entry not in merged:
            merged.append(entry)
    return json.dumps(merged)


def upgrade():
    bind = op.get_bind()

    file_datasources = bind.execute(
        sa.text(
            "SELECT id, owner_id FROM datasource "
            "WHERE source_type = :file_type ORDER BY owner_id, id"
        ),
        {"file_type": FILE_SOURCE_TYPE},
    ).fetchall()

    by_owner: dict[str, list[str]] = {}
    for ds_id, owner_id in file_datasources:
        by_owner.setdefault(str(owner_id), []).append(str(ds_id))

    for owner_id, ds_ids in by_owner.items():
        pool_id = ds_ids[0]
        bind.execute(
            sa.text("UPDATE datasource SET name = :name WHERE id = :pool_id"),
            {"name": POOL_NAME, "pool_id": pool_id},
        )

        for old_id in ds_ids[1:]:
            bind.execute(
                sa.text(
                    "UPDATE uploadedfile SET datasource_id = :pool_id "
                    "WHERE datasource_id = :old_id"
                ),
                {"pool_id": pool_id, "old_id": old_id},
            )

            old_links = bind.execute(
                sa.text(
                    "SELECT knowledge_base_id, selection "
                    "FROM knowledgebasedatasourcelink WHERE datasource_id = :old_id"
                ),
                {"old_id": old_id},
            ).fetchall()

            for kb_id, selection in old_links:
                pool_link = bind.execute(
                    sa.text(
                        "SELECT selection FROM knowledgebasedatasourcelink "
                        "WHERE knowledge_base_id = :kb_id AND datasource_id = :pool_id"
                    ),
                    {"kb_id": kb_id, "pool_id": pool_id},
                ).fetchone()

                if pool_link is None:
                    bind.execute(
                        sa.text(
                            "INSERT INTO knowledgebasedatasourcelink "
                            "(knowledge_base_id, datasource_id, selection) "
                            "VALUES (:kb_id, :pool_id, :selection)"
                        ),
                        {
                            "kb_id": kb_id,
                            "pool_id": pool_id,
                            "selection": json.dumps(_parse_selection(selection)),
                        },
                    )
                else:
                    bind.execute(
                        sa.text(
                            "UPDATE knowledgebasedatasourcelink "
                            "SET selection = :selection "
                            "WHERE knowledge_base_id = :kb_id "
                            "AND datasource_id = :pool_id"
                        ),
                        {
                            "kb_id": kb_id,
                            "pool_id": pool_id,
                            "selection": _merge_selections(
                                _parse_selection(pool_link[0]),
                                _parse_selection(selection),
                            ),
                        },
                    )

            bind.execute(
                sa.text(
                    "DELETE FROM knowledgebasedatasourcelink "
                    "WHERE datasource_id = :old_id"
                ),
                {"old_id": old_id},
            )
            bind.execute(
                sa.text("DELETE FROM datasource WHERE id = :old_id"),
                {"old_id": old_id},
            )

    op.drop_column('chatbot', 'datasource_types')


def downgrade():
    # the datasource consolidation is not reversible; only the column
    # comes back, recomputed lazily as empty
    op.add_column(
        'chatbot',
        sa.Column('datasource_types', sa.String(), nullable=False, server_default=''),
    )
