"""library urls

Adds the libraryurl table: the per-user pool of web pages a chatbot can
use as a knowledge source. Rows belong to a URL datasource
(SourceType.URL) owned by the user, mirroring the file pool.

Also folds the earlier per-chatbot URL datasources into that pool. Those
carried the address inline in the knowledge-base link selection
("url:https://..."); each address becomes a libraryurl row and the link
is rewritten onto the pool as "url:<row id>". Their fetched copies in
object storage are left behind: they live under the old datasource's
prefix and the worker re-fetches into the pool's prefix on the next
synchronization.

Revision ID: c4a7f81b2e35
Revises: b7c2d9e4f1a8
Create Date: 2026-09-07

"""
import json
import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
import sqlmodel.sql.sqltypes
from alembic import op

# revision identifiers, used by Alembic.
revision = 'c4a7f81b2e35'
down_revision = 'b7c2d9e4f1a8'
branch_labels = None
depends_on = None

# SourceType.URL wire value (app.models.enums)
URL_SOURCE_TYPE = 4
POOL_NAME = 'Library web pages'


def _parse_selection(selection):
    if not selection:
        return []
    try:
        parsed = json.loads(selection)
        return parsed if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        return []


def upgrade():
    op.create_table(
        'libraryurl',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('datasource_id', sa.Uuid(), nullable=False),
        sa.Column('url', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('added_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['datasource_id'], ['datasource.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('datasource_id', 'url', name='uq_libraryurl'),
    )

    bind = op.get_bind()
    now = datetime.now(UTC)

    url_datasources = bind.execute(
        sa.text(
            "SELECT id, owner_id FROM datasource "
            "WHERE source_type = :url_type ORDER BY owner_id, id"
        ),
        {"url_type": URL_SOURCE_TYPE},
    ).fetchall()

    by_owner = {}
    for ds_id, owner_id in url_datasources:
        by_owner.setdefault(str(owner_id), []).append(str(ds_id))

    for owner_id, ds_ids in by_owner.items():
        pool_id = ds_ids[0]
        bind.execute(
            sa.text("UPDATE datasource SET name = :name WHERE id = :pool_id"),
            {"name": POOL_NAME, "pool_id": pool_id},
        )

        # address -> libraryurl id, so the same page shared by several
        # chatbots ends up as one pool row
        row_id_by_url = {}

        for old_id in ds_ids:
            old_links = bind.execute(
                sa.text(
                    "SELECT knowledge_base_id, selection "
                    "FROM knowledgebasedatasourcelink WHERE datasource_id = :old_id"
                ),
                {"old_id": old_id},
            ).fetchall()

            for kb_id, selection in old_links:
                rewritten = []
                for entry in _parse_selection(selection):
                    if not isinstance(entry, str) or not entry.startswith("url:"):
                        continue
                    url = entry.split(":", 1)[1].strip()
                    if not url:
                        continue
                    row_id = row_id_by_url.get(url)
                    if row_id is None:
                        row_id = str(uuid.uuid4())
                        row_id_by_url[url] = row_id
                        bind.execute(
                            sa.text(
                                "INSERT INTO libraryurl "
                                "(id, datasource_id, url, added_at) "
                                "VALUES (:id, :pool_id, :url, :added_at)"
                            ),
                            {
                                "id": row_id,
                                "pool_id": pool_id,
                                "url": url,
                                "added_at": now,
                            },
                        )
                    rewritten.append(f"url:{row_id}")

                bind.execute(
                    sa.text(
                        "DELETE FROM knowledgebasedatasourcelink "
                        "WHERE knowledge_base_id = :kb_id "
                        "AND datasource_id = :old_id"
                    ),
                    {"kb_id": kb_id, "old_id": old_id},
                )

                if not rewritten:
                    continue

                # several old datasources can feed the same knowledge base;
                # union their selections onto the single pool link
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
                            "selection": json.dumps(rewritten),
                        },
                    )
                else:
                    merged = _parse_selection(pool_link[0])
                    merged.extend(e for e in rewritten if e not in merged)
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
                            "selection": json.dumps(merged),
                        },
                    )

        for old_id in ds_ids[1:]:
            bind.execute(
                sa.text("DELETE FROM datasource WHERE id = :old_id"),
                {"old_id": old_id},
            )


def downgrade():
    # the datasource consolidation is not reversible; the addresses go with
    # the table they were moved into
    op.drop_table('libraryurl')
