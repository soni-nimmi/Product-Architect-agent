"""HTTP adapters for clinic booking."""

from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from app.core.errors import AppError
from app.schemas.booking import BookingCreate, BookingOut, SlotOut
from app.services import booking as booking_service

router = APIRouter(prefix="/api", tags=["booking"])


@router.get("/clinic")
def get_clinic():
    return booking_service.clinic_info()


@router.get("/slots", response_model=list[SlotOut])
def get_slots(day: str = Query(..., description="YYYY-MM-DD")):
    try:
        return booking_service.list_available_slots(day)
    except AppError as exc:
        return JSONResponse(exc.to_dict(), status_code=exc.status)


@router.post("/bookings", response_model=BookingOut)
def post_booking(body: BookingCreate):
    try:
        return booking_service.book_slot(body)
    except AppError as exc:
        return JSONResponse(exc.to_dict(), status_code=exc.status)
