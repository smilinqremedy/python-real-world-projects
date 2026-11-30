"""
FastAPI backend for AI-Powered Website Accessibility Auditor.
"""
from __future__ import annotations

from typing import List, Optional

from auditor import TargetValidationError, audit_html, fetch_public_html

try:
    from fastapi import FastAPI, HTTPException
    from pydantic import BaseModel, Field

    class UrlAuditRequest(BaseModel):
        url: str = Field(..., min_length=8, max_length=2000)
        allowed_domains: Optional[List[str]] = None

    class HtmlAuditRequest(BaseModel):
        html: str = Field(..., min_length=1, max_length=1000000)
        source_label: str = Field(default="submitted.html")

    app = FastAPI(title="Website Accessibility Auditor API", version="1.0.0")

    @app.post("/audit/url")
    def audit_url_endpoint(req: UrlAuditRequest):
        try:
            allow = set(req.allowed_domains) if req.allowed_domains else None
            html = fetch_public_html(req.url, allowed_domains=allow)
            return audit_html(html, source_label=req.url)
        except TargetValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/audit/html")
    def audit_html_endpoint(req: HtmlAuditRequest):
        try:
            return audit_html(req.html, source_label=req.source_label)
        except TargetValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

except ImportError:
    app = None
