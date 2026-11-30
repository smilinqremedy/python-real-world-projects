"""
FastAPI backend for AI-Powered Multilingual Text Translation Assistant.
Falls back cleanly with a clear message if FastAPI is not installed.
"""
from __future__ import annotations

from typing import Optional

from storage import TranslationHistoryStore
from translator import SUPPORTED_LANGUAGES, TranslationEngine, TranslationError

engine = TranslationEngine()
store = TranslationHistoryStore()

try:
    from fastapi import FastAPI, HTTPException
    from pydantic import BaseModel, Field

    class TranslateRequest(BaseModel):
        text: str = Field(..., min_length=1, max_length=5000)
        source_language: str = Field(default="auto")
        target_language: str = Field(default="es")

    app = FastAPI(title="Multilingual Translation Assistant API", version="1.0.0")

    @app.get("/languages")
    def get_languages():
        return {"supported_languages": SUPPORTED_LANGUAGES}

    @app.post("/translate")
    def translate_text(req: TranslateRequest):
        try:
            res = engine.translate(req.text, source_lang=req.source_language, target_lang=req.target_language)
        except TranslationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        record_id = store.save_record(
            res.source_language,
            res.detected_language,
            res.target_language,
            res.original_text,
            res.translated_text,
            res.backend_used,
        )
        return {
            "id": record_id,
            "detected_language": res.detected_language,
            "detection_confidence": res.detection_confidence,
            "target_language": res.target_language,
            "translated_text": res.translated_text,
            "paragraph_count": res.paragraph_count,
            "backend_used": res.backend_used,
            "disclaimer": res.disclaimer,
        }

    @app.get("/history")
    def get_history(limit: int = 25):
        return {"items": store.list_history(limit=limit)}

except ImportError:
    app = None
