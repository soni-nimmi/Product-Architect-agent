"""FastAPI entrypoint for the dental clinic booking app."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.bookings import router as booking_router
from app.core.errors import AppError
from app.services.booking import bootstrap

WEB = Path(__file__).resolve().parents[1] / "web"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    bootstrap()
    yield


app = FastAPI(title="Dental Clinic Booking", version="1.0.0", lifespan=lifespan)
app.include_router(booking_router)


@app.exception_handler(AppError)
async def app_error_handler(_request: Request, exc: AppError):
    return JSONResponse(exc.to_dict(), status_code=exc.status)


app.mount("/", StaticFiles(directory=str(WEB), html=True), name="web")
