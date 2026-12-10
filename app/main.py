"""FastAPI 应用：/api/sop-review 复核队列接口。"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from .routers import reviews


def create_app() -> FastAPI:
    app = FastAPI(title="SOP 复盘 · 跳过原因复核队列", version="1.0.0")
    app.include_router(reviews.router)

    def _on_value_error(request, exc):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    app.add_exception_handler(ValueError, _on_value_error)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    return app


app = create_app()
