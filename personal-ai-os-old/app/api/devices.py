from __future__ import annotations

import hashlib
import logging
import re
import secrets
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.db.engine import get_session_factory
from app.db.models import Device

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/devices", tags=["devices"])


# ─── Schemas ───

class DeviceRegisterRequest(BaseModel):
    code: str = Field(..., min_length=6, max_length=12, description="One-time code from bot")


class DeviceRegisterResponse(BaseModel):
    device_id: int
    device_token: str
    device_name: str
    created_at: str


class DeviceInfoResponse(BaseModel):
    device_id: int
    device_name: str
    device_type: str
    is_active: bool
    last_seen_at: str | None
    created_at: str


# ─── Helpers ───

def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def generate_device_token() -> str:
    return secrets.token_urlsafe(32)


def generate_registration_code() -> str:
    # Format: PC-XXXX or PH-XXXX (8 chars total)
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no confusing chars
    return "PC-" + "".join(secrets.choice(alphabet) for _ in range(4))


REGISTRATION_CODE_PATTERN = re.compile(r"^(PC|PH)-[A-Z0-9]{4}$")


def validate_registration_code(code: str) -> str:
    """Validate registration code format and return normalized code."""
    if not REGISTRATION_CODE_PATTERN.match(code):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid registration code format. Expected PC-XXXX or PH-XXXX.",
        )
    return code


async def verify_device_token(
    authorization: Annotated[str | None, Header()] = None,
) -> tuple[int, Device]:
    """Verify Bearer token and return (user_id, device)."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing or invalid Authorization header")

    token = authorization[7:]
    token_hash = hash_token(token)

    async with get_session_factory()() as session:
        stmt = select(Device).where(Device.token_hash == token_hash, Device.is_active.is_(True))
        result = await session.execute(stmt)
        device = result.scalar_one_or_none()

        if not device:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or revoked device token")

        # Update last_seen
        device.last_seen_at = datetime.now(UTC)
        await session.commit()

        return device.user_id, device


# ─── Endpoints ───

@router.post("/register", response_model=DeviceRegisterResponse, status_code=status.HTTP_201_CREATED)
async def register_device(payload: DeviceRegisterRequest) -> DeviceRegisterResponse:
    """Exchange one-time registration code for permanent device token."""
    code = validate_registration_code(payload.code.strip().upper())

    async with get_session_factory()() as session:
        stmt = select(Device).where(Device.pending_code == code, Device.code_expires_at > datetime.now(UTC))
        result = await session.execute(stmt)
        device = result.scalar_one_or_none()

        if not device:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired registration code")

        # Prevent double-registration: device already has a permanent token
        if device.is_active and device.token_hash:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Device already registered. Use the existing token.",
            )

        # Generate permanent token
        device_token = generate_device_token()
        device.token_hash = hash_token(device_token)
        device.token_prefix = device_token[:8]
        device.pending_code = None
        device.code_expires_at = None
        device.is_active = True
        device.last_seen_at = datetime.now(UTC)

        await session.commit()
        await session.refresh(device)

        logger.info("Device registered: id=%s name=%s type=%s", device.id, device.device_name, device.device_type)

        return DeviceRegisterResponse(
            device_id=device.id,
            device_token=device_token,
            device_name=device.device_name,
            created_at=device.created_at.isoformat(),
        )


@router.get("/me", response_model=DeviceInfoResponse)
async def get_device_info(
    auth: Annotated[tuple[int, Device], Depends(verify_device_token)],
) -> DeviceInfoResponse:
    """Get current device info (health check)."""
    _, device = auth
    return DeviceInfoResponse(
        device_id=device.id,
        device_name=device.device_name,
        device_type=device.device_type,
        is_active=device.is_active,
        last_seen_at=device.last_seen_at.isoformat() if device.last_seen_at else None,
        created_at=device.created_at.isoformat(),
    )