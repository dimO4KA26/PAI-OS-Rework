"""Fail-closed owner and device authentication."""

import hashlib

import httpx
import pytest
from fastapi import Depends
from sqlalchemy import select

from app.api.deps import Principal, require_device, require_owner_or_device, require_owner_tg
from app.core.config import Settings
from app.db import Device, User, session_scope
from app.db.repositories import DeviceRepository
from app.main import create_app


@pytest.mark.asyncio
async def test_owner_auth_is_fail_closed(database, sign_init_data):
    settings = Settings(telegram_bot_token="bot-token", owner_telegram_id=None)
    app = create_app(settings, database)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.post("/api/v1/devices", json={"name": "iPhone"})).status_code == 401
        raw = sign_init_data("bot-token", 123)
        response = await client.post(
            "/api/v1/devices", json={"name": "iPhone"}, headers={"X-Telegram-Init-Data": raw}
        )
        assert response.status_code == 401


@pytest.mark.asyncio
async def test_owner_hmac_and_single_owner(database, sign_init_data):
    settings = Settings(telegram_bot_token="bot-token", owner_telegram_id=123)
    app = create_app(settings, database)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        raw = sign_init_data("bot-token", 123)
        bad = raw.replace("query_id=test-query", "query_id=changed")
        assert (
            await client.post(
                "/api/v1/devices", json={"name": "iPhone"}, headers={"X-Telegram-Init-Data": bad}
            )
        ).status_code == 401
        other = sign_init_data("bot-token", 456)
        assert (
            await client.post(
                "/api/v1/devices", json={"name": "iPhone"}, headers={"X-Telegram-Init-Data": other}
            )
        ).status_code == 403
        response = await client.post(
            "/api/v1/devices",
            json={"name": "iPhone", "platform": "ios"},
            headers={"X-Telegram-Init-Data": raw},
        )
        assert response.status_code == 201
        assert response.json()["name"] == "iPhone"
        assert response.json()["token"]
        assert "token_hash" not in response.json()


@pytest.mark.asyncio
async def test_two_devices_and_bearer_auth(database, sign_init_data):
    settings = Settings(telegram_bot_token="bot-token", owner_telegram_id=123)
    app = create_app(settings, database)

    @app.get("/test/device")
    async def device_route(principal: Principal = Depends(require_device)):
        return {"user_id": principal.user_id, "device_id": principal.device_id}

    @app.get("/test/owner")
    async def owner_route(principal: Principal = Depends(require_owner_tg)):
        return {"user_id": principal.user_id, "kind": principal.kind}

    @app.get("/test/either")
    async def either_route(principal: Principal = Depends(require_owner_or_device)):
        return {"user_id": principal.user_id, "kind": principal.kind}

    raw = sign_init_data("bot-token", 123)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        headers = {"X-Telegram-Init-Data": raw}
        first = await client.post("/api/v1/devices", json={"name": "iPhone"}, headers=headers)
        second = await client.post("/api/v1/devices", json={"name": "Windows"}, headers=headers)
        assert first.status_code == second.status_code == 201
        tokens = [first.json()["token"], second.json()["token"]]
        assert tokens[0] != tokens[1]
        for token in tokens:
            response = await client.get(
                "/test/device", headers={"Authorization": f"Bearer {token}"}
            )
            assert response.status_code == 200
            assert response.json()["device_id"] in {first.json()["id"], second.json()["id"]}
        assert (await client.get("/test/device")).status_code == 401
        assert (
            await client.get("/test/device", headers={"Authorization": "Bearer wrong"})
        ).status_code == 401
        assert (await client.get("/test/owner", headers=headers)).status_code == 200
        assert (await client.get("/test/either", headers=headers)).json()["kind"] == "owner"
        assert (
            await client.get("/test/either", headers={"Authorization": f"Bearer {tokens[0]}"})
        ).json()["kind"] == "device"
        assert (await client.get("/test/either")).status_code == 401

    async with session_scope(database) as session:
        devices = list((await session.scalars(select(Device).order_by(Device.id))).all())
        assert len(devices) == 2
        assert {device.token_hash for device in devices} == {
            hashlib.sha256(token.encode()).hexdigest() for token in tokens
        }
        assert all(device.token_hash not in tokens for device in devices)
        user = await session.scalar(select(User))
        assert user is not None and user.telegram_id == 123
        assert await DeviceRepository(session).revoke(devices[0].id, user.id)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (
            await client.get("/test/device", headers={"Authorization": f"Bearer {tokens[0]}"})
        ).status_code == 401


@pytest.mark.asyncio
async def test_device_revoke_and_rotate_invalidate_old_token_immediately(
    database, sign_init_data
):
    settings = Settings(telegram_bot_token="bot-token", owner_telegram_id=123)
    app = create_app(settings, database)

    @app.get("/test/device")
    async def device_route(principal: Principal = Depends(require_device)):
        return {"device_id": principal.device_id}

    owner = {"X-Telegram-Init-Data": sign_init_data("bot-token", 123)}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        registered = await client.post(
            "/api/v1/devices", json={"name": "iPhone", "platform": "ios"}, headers=owner
        )
        assert registered.status_code == 201
        device_id = registered.json()["id"]
        old_token = registered.json()["token"]
        bearer_old = {"Authorization": f"Bearer {old_token}"}
        assert (await client.get("/test/device", headers=bearer_old)).status_code == 200

        # Rotate is owner-only, and unknown devices are a clean 404.
        assert (await client.post(f"/api/v1/devices/{device_id}/rotate")).status_code == 401
        assert (
            await client.post("/api/v1/devices/9999/rotate", headers=owner)
        ).status_code == 404
        assert (await client.delete("/api/v1/devices/9999", headers=owner)).status_code == 404
        assert (await client.delete(f"/api/v1/devices/{device_id}")).status_code == 401

        rotated = await client.post(f"/api/v1/devices/{device_id}/rotate", headers=owner)
        assert rotated.status_code == 200
        body = rotated.json()
        assert body["id"] == device_id and body["name"] == "iPhone"
        new_token = body["token"]
        assert new_token and new_token != old_token

        # The old token dies immediately; the new one works.
        assert (await client.get("/test/device", headers=bearer_old)).status_code == 401
        bearer_new = {"Authorization": f"Bearer {new_token}"}
        assert (await client.get("/test/device", headers=bearer_new)).status_code == 200

        async with session_scope(database) as session:
            device = await session.get(Device, device_id)
            assert device is not None and device.revoked_at is None
            assert device.token_hash == hashlib.sha256(new_token.encode()).hexdigest()
            assert device.token_hash != new_token

        # Revoke: 204, and the (rotated) token stops working at once.
        deleted = await client.delete(f"/api/v1/devices/{device_id}", headers=owner)
        assert deleted.status_code == 204
        assert (await client.get("/test/device", headers=bearer_new)).status_code == 401

        async with session_scope(database) as session:
            device = await session.get(Device, device_id)
            assert device is not None and device.revoked_at is not None
            assert await DeviceRepository(session).get_by_token(new_token) is None
