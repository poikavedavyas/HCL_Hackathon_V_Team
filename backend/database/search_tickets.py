"""Retrieve up to three historical tickets by cosine similarity."""

import json
import os
from collections.abc import Sequence

import psycopg
from psycopg.rows import dict_row


def search_tickets(
    embedding: Sequence[float], category: str | None = None
) -> list[dict]:
    vector = json.dumps(list(embedding), allow_nan=False)
    database_url = os.environ["DATABASE_URL"]
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        return conn.execute(
            """
            SELECT id, title, description, category, subcategory, priority, resolution,
                   1 - (embedding <=> %(vector)s::vector) AS similarity
            FROM historical_tickets
            WHERE (%(category)s::text IS NULL OR category = %(category)s)
            ORDER BY embedding <=> %(vector)s::vector, id
            LIMIT 3
            """,
            {"vector": vector, "category": category},
        ).fetchall()
