"""ASGI entrypoint for Vercel Python runtime and local uvicorn development."""

from __future__ import annotations

from app.adapters.web.app import create_app

app = create_app()
