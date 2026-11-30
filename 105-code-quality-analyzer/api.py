"""
FastAPI backend for AI-Powered Software Code Quality Analyzer.
Analyzes Python source statically without executing uploaded code.
"""
from __future__ import annotations

from analyzer import analyze_source

try:
    from fastapi import FastAPI, HTTPException
    from pydantic import BaseModel, Field

    class CodeAnalysisRequest(BaseModel):
        source_code: str = Field(..., min_length=1, max_length=200000)
        filename: str = Field(default="uploaded.py")
        max_line_length: int = Field(default=100, ge=60, le=200)
        max_function_lines: int = Field(default=40, ge=10, le=200)
        max_complexity: int = Field(default=10, ge=2, le=50)

    app = FastAPI(title="Software Code Quality Analyzer API", version="1.0.0")

    @app.post("/analyze")
    def analyze_code_endpoint(req: CodeAnalysisRequest):
        try:
            return analyze_source(
                req.source_code,
                filename=req.filename,
                max_line_length=req.max_line_length,
                max_function_lines=req.max_function_lines,
                max_complexity=req.max_complexity,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

except ImportError:
    app = None
