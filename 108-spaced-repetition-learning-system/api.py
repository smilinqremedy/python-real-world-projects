"""
FastAPI backend for Intelligent Spaced-Repetition Learning System.
"""
from __future__ import annotations

from typing import Optional

from storage import SpacedRepetitionService

service = SpacedRepetitionService()

try:
    from fastapi import FastAPI, HTTPException
    from pydantic import BaseModel, Field

    class TopicCreate(BaseModel):
        name: str = Field(..., min_length=1, max_length=120)
        description: str = Field(default="", max_length=500)

    class CardCreate(BaseModel):
        topic_id: int
        question: str = Field(..., min_length=1, max_length=1000)
        answer: str = Field(..., min_length=1, max_length=2000)

    class ReviewSubmit(BaseModel):
        quality: int = Field(..., ge=0, le=5)
        algorithm: str = Field(default="sm2")

    app = FastAPI(title="Spaced-Repetition Learning API", version="1.0.0")

    @app.post("/topics")
    def create_topic(req: TopicCreate):
        try:
            topic_id = service.create_topic(req.name, req.description)
            return {"topic_id": topic_id, "name": req.name}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/topics")
    def list_topics():
        return {"topics": service.list_topics()}

    @app.post("/cards")
    def add_card(req: CardCreate):
        try:
            card_id = service.add_flashcard(req.topic_id, req.question, req.answer)
            return {"card_id": card_id}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/reviews/due")
    def due_cards(topic_id: Optional[int] = None):
        return {"due_cards": service.get_due_cards(topic_id=topic_id)}

    @app.get("/reviews/upcoming")
    def upcoming(days: int = 7):
        return {"upcoming": service.get_upcoming_schedule(within_days=days)}

    @app.post("/cards/{card_id}/review")
    def submit_review(card_id: int, req: ReviewSubmit):
        try:
            return service.record_review(card_id, quality=req.quality, algorithm=req.algorithm)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/stats")
    def get_stats():
        return service.get_learning_statistics()

except ImportError:
    app = None
