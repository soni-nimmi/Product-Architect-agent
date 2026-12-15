"""Boundary validation shapes (not ORM models)."""

from __future__ import annotations

from pydantic import BaseModel, EmailStr, Field, field_validator


class SlotOut(BaseModel):
    id: int
    starts_at: str
    ends_at: str
    available: bool


class BookingCreate(BaseModel):
    slot_id: int = Field(..., ge=1)
    patient_name: str = Field(..., min_length=1, max_length=120)
    patient_phone: str = Field(..., min_length=7, max_length=40)
    patient_email: EmailStr | None = None
    notes: str | None = Field(None, max_length=500)

    @field_validator("patient_name", "patient_phone")
    @classmethod
    def strip_required(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v


class BookingOut(BaseModel):
    id: int
    slot_id: int
    starts_at: str
    ends_at: str
    patient_name: str
    patient_phone: str
    patient_email: str | None
    status: str
    confirmation_queued: bool
