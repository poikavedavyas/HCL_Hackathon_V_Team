"""Keep incoming tickets separate until an analyst approves a resolution."""

import json
import os
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb


class ApprovalConflict(Exception):
    """The ticket already has a different approved resolution or label."""


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=3)


def initialize_review_table() -> None:
    schema = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    with connect() as connection:
        connection.execute(schema)


def save_pending_ticket(
    title: str, description: str, embedding: list[float], analysis: dict,
    created_at: datetime, recommended_at: datetime | None,
) -> UUID:
    ticket_id = uuid4()
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO incoming_tickets
                (id, title, description, embedding, analysis, created_at, recommended_at)
            VALUES (%s, %s, %s, %s::vector, %s, %s, %s)
            """,
            (
                ticket_id, title, description, json.dumps(embedding, allow_nan=False),
                Jsonb(analysis), created_at, recommended_at,
            ),
        )
    return ticket_id


def save_feedback(ticket_id: UUID, feedback: str, note: str) -> bool:
    with connect() as connection:
        result = connection.execute(
            """
            UPDATE incoming_tickets
            SET feedback = %s, feedback_note = %s, feedback_at = now()
            WHERE id = %s
            """,
            (feedback, note, ticket_id),
        )
        return result.rowcount == 1


def resolution_timing() -> dict:
    """Summarize elapsed time for tickets resolved through this prototype."""
    with connect() as connection:
        count, mean_seconds = connection.execute(
            """
            SELECT count(*), avg(extract(epoch FROM resolved_at - created_at))
            FROM incoming_tickets
            WHERE resolved_at IS NOT NULL
            """
        ).fetchone()
    return {
        "resolved_tickets": count,
        "assisted_mttr_seconds": float(mean_seconds) if mean_seconds is not None else None,
    }


def approve_ticket(
    ticket_id: UUID, category: str, subcategory: str, priority: str, resolution: str,
) -> str | None:
    approved_fields = (category, subcategory, priority, resolution)
    with connect() as connection:
        ticket = connection.execute(
            "SELECT historical_id FROM incoming_tickets WHERE id = %s FOR UPDATE",
            (ticket_id,),
        ).fetchone()
        if ticket is None:
            return None

        if historical_id := ticket[0]:
            previous = connection.execute(
                """
                SELECT category, subcategory, priority, resolution
                FROM historical_tickets WHERE id = %s
                """,
                (historical_id,),
            ).fetchone()
            if previous != approved_fields:
                raise ApprovalConflict
            return historical_id

        historical_id = f"TKT-{ticket_id}"
        connection.execute(
            """
            INSERT INTO historical_tickets
                (id, title, description, category, subcategory, priority, resolution, embedding)
            SELECT %s, title, description, %s, %s, %s, %s, embedding
            FROM incoming_tickets WHERE id = %s
            """,
            (historical_id, *approved_fields, ticket_id),
        )
        connection.execute(
            """
            UPDATE incoming_tickets
            SET historical_id = %s, resolved_at = now()
            WHERE id = %s
            """,
            (historical_id, ticket_id),
        )
    return historical_id
