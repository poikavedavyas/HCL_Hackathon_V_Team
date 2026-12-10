"""Analyze incoming tickets against approved historical tickets."""

import logging
import os
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

import psycopg
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .database.search_tickets import search_tickets
from .database.ticket_review import (
    ApprovalConflict,
    approve_ticket,
    initialize_review_table,
    resolution_timing,
    save_feedback,
    save_pending_ticket,
)
from .embedding import embed_ticket
from .rag import recommend_fix

@asynccontextmanager
async def lifespan(_app: FastAPI):
    initialize_review_table()
    yield


app = FastAPI(title="IT Ticket Assistant", lifespan=lifespan)
logger = logging.getLogger(__name__)

# Initial demo thresholds. Adjust them after evaluating labelled examples.
CATEGORY_MATCH_MIN = 0.60
CATEGORY_VOTE_MIN = 0.65
RESOLUTION_MATCH_MIN = 0.70


class TicketInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=3000)


class FeedbackInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    feedback: Literal["useful", "incorrect", "unresolved"]
    note: str = Field(default="", max_length=2000)


class ApprovalInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    category: str = Field(min_length=1, max_length=100)
    subcategory: str = Field(min_length=1, max_length=100)
    priority: Literal["low", "medium", "high", "unspecified"]
    resolution: str = Field(min_length=1, max_length=6000)

    @field_validator("category", "subcategory")
    @classmethod
    def require_confirmed_label(cls, value: str) -> str:
        if value.casefold() in {"uncategorized", "unknown", "needs review", "other"}:
            raise ValueError("Enter a confirmed category or subcategory.")
        return value

    @field_validator("resolution")
    @classmethod
    def require_documented_resolution(cls, value: str) -> str:
        if value.casefold() in {"n/a", "none", "unknown", "unresolved", "pending", "needs review"}:
            raise ValueError("Document what resolved the issue.")
        return value


def vote_for_label(matches: list[dict], field: str) -> str | None:
    scores = Counter()
    counts = Counter()
    for match in matches:
        label = match[field]
        if label and label not in {"Other", "Needs review"}:
            scores[label] += match["similarity"]
            counts[label] += 1

    if not scores:
        return None
    label, score = scores.most_common(1)[0]
    if counts[label] >= 2 and score / scores.total() >= CATEGORY_VOTE_MIN:
        return label
    return None


def eligible_resolutions(matches: list[dict]) -> list[dict]:
    return [
        match for match in matches
        if match["similarity"] >= RESOLUTION_MATCH_MIN and match["resolution"].strip()
    ][:3]


@app.get("/health")
def health() -> dict:
    try:
        with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=3) as connection:
            connection.execute("SELECT 1").fetchone()
    except (KeyError, psycopg.Error) as exc:
        raise HTTPException(status_code=503, detail="PostgreSQL is unavailable.") from exc
    return {"status": "ok"}


@app.get("/api/metrics")
def metrics() -> dict:
    try:
        return resolution_timing()
    except (KeyError, psycopg.Error) as exc:
        raise HTTPException(status_code=503, detail="Resolution timing is unavailable.") from exc


@app.post("/api/tickets/analyze")
def analyze_ticket(ticket: TicketInput) -> dict:
    created_at = datetime.now(timezone.utc)
    if not os.getenv("DATABASE_URL"):
        raise HTTPException(status_code=503, detail="PostgreSQL is unavailable.")

    try:
        vector = embed_ticket(ticket.title, ticket.description, os.getenv("MINILM_MODEL_DIR"))
    except (RuntimeError, OSError, ValueError) as exc:
        logger.exception("MiniLM embedding failed")
        raise HTTPException(status_code=503, detail="The embedding model is unavailable.") from exc

    try:
        neighbours = search_tickets(vector)
        votes = [match for match in neighbours if match["similarity"] >= CATEGORY_MATCH_MIN]
        category = vote_for_label(votes, "category")
        subcategory = vote_for_label(
            [match for match in votes if match["category"] == category], "subcategory"
        )
        candidates = search_tickets(vector, category) if category else neighbours
        matches = eligible_resolutions(candidates)
        if category and not matches:
            matches = eligible_resolutions(neighbours)
    except psycopg.Error as exc:
        logger.exception("Historical ticket search failed")
        raise HTTPException(status_code=503, detail="Historical ticket search is unavailable.") from exc

    result = {
        "category": category,
        "subcategory": subcategory,
        "matches": matches,
        "recommendation": None,
        "status": "needs_review",
        "message": "No relevant previous problem found. Analyst review required.",
    }
    recommended_at = None
    if matches:
        recommendation, message = recommend_fix(ticket.title, ticket.description, matches)
        result["recommendation"] = recommendation
        result["message"] = message
        if recommendation is not None:
            recommended_at = datetime.now(timezone.utc)
            if category is not None:
                result["status"] = "recommendation_ready"

    try:
        result["ticket_id"] = save_pending_ticket(
            ticket.title, ticket.description, vector, result, created_at, recommended_at
        )
    except psycopg.Error as exc:
        logger.exception("Could not save pending ticket")
        raise HTTPException(status_code=503, detail="Could not save the ticket for review.") from exc
    return result


@app.post("/api/tickets/{ticket_id}/feedback")
def record_feedback(ticket_id: UUID, review: FeedbackInput) -> dict:
    try:
        saved = save_feedback(ticket_id, review.feedback, review.note)
    except psycopg.Error as exc:
        logger.exception("Could not save feedback")
        raise HTTPException(status_code=503, detail="Could not save analyst feedback.") from exc
    if not saved:
        raise HTTPException(status_code=404, detail="Ticket not found.")
    return {"ticket_id": ticket_id, "feedback": review.feedback}


@app.post("/api/tickets/{ticket_id}/approve")
def approve(ticket_id: UUID, approval: ApprovalInput) -> dict:
    try:
        historical_id = approve_ticket(ticket_id, **approval.model_dump())
    except ApprovalConflict as exc:
        raise HTTPException(
            status_code=409, detail="This ticket already has a different approved result."
        ) from exc
    except psycopg.Error as exc:
        logger.exception("Could not approve ticket")
        raise HTTPException(status_code=503, detail="Could not add the approved ticket to history.") from exc
    if historical_id is None:
        raise HTTPException(status_code=404, detail="Ticket not found.")
    return {"ticket_id": ticket_id, "status": "approved", "historical_id": historical_id}
