"""Import the project's historical ticket CSV into PostgreSQL."""

import argparse
import os
from pathlib import Path

import psycopg


DATABASE_FOLDER = Path(__file__).resolve().parent
PROJECT_FOLDER = DATABASE_FOLDER.parents[1]
DEFAULT_CSV = PROJECT_FOLDER / "dataset" / "historical_tickets.csv"


def import_tickets(database_url: str, csv_path: Path = DEFAULT_CSV) -> int:
    schema = (DATABASE_FOLDER / "schema.sql").read_text(encoding="utf-8")
    with csv_path.open("rb") as source, psycopg.connect(database_url) as conn:
        conn.execute(schema)
        conn.execute(
            "CREATE TEMP TABLE ticket_import (LIKE historical_tickets INCLUDING ALL) "
            "ON COMMIT DROP"
        )
        with conn.cursor().copy(
            "COPY ticket_import "
            "(id, title, description, category, subcategory, priority, resolution, embedding) "
            "FROM STDIN WITH (FORMAT CSV, HEADER TRUE, ENCODING 'UTF8')"
        ) as copy:
            while chunk := source.read(64 * 1024):
                copy.write(chunk)

        return conn.execute(
            """
            INSERT INTO historical_tickets
                (id, title, description, category, subcategory, priority, resolution, embedding)
            SELECT id, title, description, category, subcategory, priority, resolution, embedding
            FROM ticket_import
            ON CONFLICT (id) DO UPDATE SET
                title = EXCLUDED.title,
                description = EXCLUDED.description,
                category = EXCLUDED.category,
                subcategory = EXCLUDED.subcategory,
                priority = EXCLUDED.priority,
                resolution = EXCLUDED.resolution,
                embedding = EXCLUDED.embedding
            """
        ).rowcount


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    args = parser.parse_args()
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        parser.error("Set the DATABASE_URL environment variable first.")
    print(f"Imported {import_tickets(database_url, args.csv)} historical tickets.")
