"""Capture intake: JSON captures, multipart uploads and re-enrichment."""

import socket
from pathlib import Path

import httpx
import pytest

from app.core.config import Settings
from app.db import session_scope
from app.db.repositories import CaptureRepository, DeviceRepository, UserRepository
from app.main import create_app

VIDEO_URL = "https://www.youtube.com/watch?v=abc123"


def public_dns(monkeypatch):
    """Make every hostname resolve to a public IP (no real DNS in tests)."""

    def fake_getaddrinfo(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


def make_app(database, **overrides):
    settings = Settings(telegram_bot_token="bot-token", owner_telegram_id=123, **overrides)
    return create_app(settings, database)


def owner_headers(sign_init_data):
    return {"X-Telegram-Init-Data": sign_init_data("bot-token", 123)}


def client_for(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_create_text_and_video_captures(database, sign_init_data, monkeypatch):
    public_dns(monkeypatch)
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    async with client_for(app) as client:
        text = await client.post(
            "/api/v1/captures", json={"source": "text", "text": "купить хлеб"}, headers=headers
        )
        assert text.status_code == 201, text.text
        assert text.json()["source"] == "text" and text.json()["status"] == "pending"

        video = await client.post(
            "/api/v1/captures", json={"source": "video", "url": VIDEO_URL}, headers=headers
        )
        assert video.status_code == 201
        capture_id = video.json()["id"]

        status = await client.get(f"/api/v1/captures/{capture_id}", headers=headers)
        assert status.status_code == 200
        assert status.json()["source"] == "video" and status.json()["status"] == "pending"

        missing_text = await client.post(
            "/api/v1/captures", json={"source": "text"}, headers=headers
        )
        assert missing_text.status_code == 422


@pytest.mark.asyncio
async def test_capture_rejects_unsafe_link(database, sign_init_data):
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    async with client_for(app) as client:
        for url in (
            "http://127.0.0.1:8000/admin",
            "http://169.254.169.254/latest/meta-data/",
            "file:///etc/passwd",
        ):
            response = await client.post(
                "/api/v1/captures", json={"source": "link", "url": url}, headers=headers
            )
            assert response.status_code in {400, 422}, url


@pytest.mark.asyncio
async def test_video_source_requires_supported_platform(database, sign_init_data, monkeypatch):
    public_dns(monkeypatch)
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    async with client_for(app) as client:
        # Public but not whitelisted: rejected as video, accepted as a plain link.
        for url in (
            "https://93.184.216.34/video.mp4",
            "https://vimeo.com/123456789",
            "https://youtube.com.evil.example/watch?v=abc",
            "https://nottiktok.com/video",
        ):
            rejected = await client.post(
                "/api/v1/captures", json={"source": "video", "url": url}, headers=headers
            )
            assert rejected.status_code == 422, (url, rejected.text)
            link = await client.post(
                "/api/v1/captures", json={"source": "link", "url": url}, headers=headers
            )
            assert link.status_code == 201, (url, link.text)
        # Whitelisted platforms (incl. subdomains / short hosts) are accepted.
        for url in (
            "https://www.youtube.com/watch?v=abc123",
            "https://youtu.be/abc123",
            "https://m.youtube.com/watch?v=abc123",
            "https://vt.tiktok.com/ZS123/",
            "https://www.instagram.com/reel/xyz/",
        ):
            accepted = await client.post(
                "/api/v1/captures", json={"source": "video", "url": url}, headers=headers
            )
            assert accepted.status_code == 201, (url, accepted.text)


@pytest.mark.asyncio
async def test_upload_photo_and_voice(database, sign_init_data, capture_paths):
    uploads = capture_paths[1]
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    async with client_for(app) as client:
        photo = await client.post(
            "/api/v1/captures/upload",
            data={"kind": "photo", "caption": "кошка"},
            files={"file": ("photo.jpg", b"\xff\xd8photo", "image/jpeg")},
            headers=headers,
        )
        assert photo.status_code == 201, photo.text
        assert photo.json()["source"] == "photo"
        saved = list(uploads.iterdir())
        assert len(saved) == 1
        assert saved[0].suffix == ".jpg"
        assert len(saved[0].stem) == 32 and saved[0].stem != "photo"

        voice = await client.post(
            "/api/v1/captures/upload",
            data={"kind": "voice", "text": "надиктовал"},
            files={"file": ("voice.mp3", b"ID3voice", "audio/mpeg")},
            headers=headers,
        )
        assert voice.status_code == 201, voice.text
        assert voice.json()["source"] == "voice"
        assert len(list(uploads.iterdir())) == 2


@pytest.mark.asyncio
async def test_upload_rejects_bad_type_size_and_traversal(database, sign_init_data, capture_paths):
    uploads = capture_paths[1]
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    async with client_for(app) as client:
        bad_mime = await client.post(
            "/api/v1/captures/upload",
            data={"kind": "photo"},
            files={"file": ("photo.jpg", b"data", "application/x-php")},
            headers=headers,
        )
        assert bad_mime.status_code == 415

        bad_extension = await client.post(
            "/api/v1/captures/upload",
            data={"kind": "photo"},
            files={"file": ("evil.php", b"data", "image/jpeg")},
            headers=headers,
        )
        assert bad_extension.status_code == 415

        too_big = await client.post(
            "/api/v1/captures/upload",
            data={"kind": "photo"},
            files={"file": ("big.jpg", b"x" * (8 * 1024 * 1024 + 1), "image/jpeg")},
            headers=headers,
        )
        assert too_big.status_code == 413

        traversal = await client.post(
            "/api/v1/captures/upload",
            data={"kind": "photo"},
            files={"file": ("../../evil.jpg", b"data", "image/jpeg")},
            headers=headers,
        )
        assert traversal.status_code == 400

        voice_too_big = await client.post(
            "/api/v1/captures/upload",
            data={"kind": "voice"},
            files={"file": ("big.ogg", b"x" * (15 * 1024 * 1024 + 1), "audio/ogg")},
            headers=headers,
        )
        assert voice_too_big.status_code == 413
    assert list(uploads.iterdir()) == []


@pytest.mark.asyncio
async def test_upload_requires_owner(database, capture_paths):
    app = make_app(database)
    async with client_for(app) as client:
        response = await client.post(
            "/api/v1/captures/upload",
            data={"kind": "photo"},
            files={"file": ("photo.jpg", b"data", "image/jpeg")},
        )
        assert response.status_code == 401
    assert list(capture_paths[1].iterdir()) == []


async def issue_device_token(database, name="iPhone"):
    """Register the owner's device and return a fresh Bearer token."""
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        device = await DeviceRepository(session).register(owner.id, name)
        token = await DeviceRepository(session).issue_token(device)
        return token, device.id


@pytest.mark.asyncio
async def test_device_token_can_upload_voice_and_photo(database, capture_paths):
    uploads = capture_paths[1]
    token, _device_id = await issue_device_token(database)
    app = make_app(database)
    headers = {"Authorization": f"Bearer {token}"}
    # iPhone Shortcuts spell the AAC/MP4 voice memo differently, and sometimes
    # send no Content-Type at all (only the `.m4a` extension is left).
    voice_variants = [
        ("voice.m4a", "audio/mp4", "audio/mp4"),
        ("voice.m4a", "audio/x-m4a", "audio/x-m4a"),
        ("voice.m4a", "audio/m4a", "audio/m4a"),
        ("voice.aac", "audio/aac", "audio/aac"),
        # Empty Content-Type: only the `.m4a` extension is left.
        ("voice.m4a", "", "audio/mp4"),
    ]
    capture_ids: list[tuple[int, str]] = []
    async with client_for(app) as client:
        for filename, content_type, stored_mime in voice_variants:
            voice = await client.post(
                "/api/v1/captures/upload",
                data={"kind": "voice", "caption": "надиктовал"},
                files={"file": (filename, b"ID3voice", content_type)},
                headers=headers,
            )
            assert voice.status_code == 201, (content_type, voice.text)
            assert voice.json()["source"] == "voice"
            assert voice.json()["status"] == "pending"
            capture_ids.append((voice.json()["id"], stored_mime))

        photo = await client.post(
            "/api/v1/captures/upload",
            data={"kind": "photo"},
            files={"file": ("IMG_0001.HEIC", b"\x00\x00heic", "image/heic")},
            headers=headers,
        )
        assert photo.status_code == 201, photo.text
        assert photo.json()["source"] == "photo"
        assert photo.json()["status"] == "pending"
        capture_ids.append((photo.json()["id"], "image/heic"))

    assert len(list(uploads.iterdir())) == len(voice_variants) + 1
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        for capture_id, stored_mime in capture_ids:
            capture = await CaptureRepository(session).get(capture_id)
            assert capture is not None
            assert capture.user_id == owner.id
            assert capture.status == "pending"
            if capture.source == "voice":
                assert capture.payload["audio"]["mime_type"] == stored_mime
                assert Path(capture.payload["audio"]["path"]).exists()
            else:
                assert capture.payload["mime_type"] == stored_mime


@pytest.mark.asyncio
async def test_upload_rejects_revoked_device_and_missing_auth(database, capture_paths):
    uploads = capture_paths[1]
    token, device_id = await issue_device_token(database)
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        assert await DeviceRepository(session).revoke(device_id, owner.id)
    app = make_app(database)
    async with client_for(app) as client:
        revoked = await client.post(
            "/api/v1/captures/upload",
            data={"kind": "voice"},
            files={"file": ("voice.m4a", b"ID3voice", "audio/mp4")},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert revoked.status_code == 401
        anonymous = await client.post(
            "/api/v1/captures/upload",
            data={"kind": "voice"},
            files={"file": ("voice.m4a", b"ID3voice", "audio/mp4")},
        )
        assert anonymous.status_code == 401
    assert list(uploads.iterdir()) == []


@pytest.mark.asyncio
async def test_capture_isolation_and_reenrich(database, sign_init_data):
    async with session_scope(database) as session:
        other = await UserRepository(session).get_or_create(456)
        foreign = await CaptureRepository(session).create(other.id, "text", {"text": "чужое"})
        foreign_id = foreign.id
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    async with client_for(app) as client:
        assert (
            await client.get(f"/api/v1/captures/{foreign_id}", headers=headers)
        ).status_code == 404
        assert (
            await client.post(f"/api/v1/captures/{foreign_id}/enrich", headers=headers)
        ).status_code == 404

        video = await client.post(
            "/api/v1/captures", json={"source": "video", "url": VIDEO_URL}, headers=headers
        )
        video_id = video.json()["id"]
        enrich = await client.post(f"/api/v1/captures/{video_id}/enrich", headers=headers)
        assert enrich.status_code == 200, enrich.text
        assert enrich.json()["status"] == "pending"

        text = await client.post(
            "/api/v1/captures", json={"source": "text", "text": "не видео"}, headers=headers
        )
        assert (
            await client.post(f"/api/v1/captures/{text.json()['id']}/enrich", headers=headers)
        ).status_code == 422


@pytest.mark.asyncio
async def test_device_token_can_post_captures(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        device = await DeviceRepository(session).register(owner.id, "iPhone")
        token = await DeviceRepository(session).issue_token(device)
    app = make_app(database)
    async with client_for(app) as client:
        response = await client.post(
            "/api/v1/captures",
            json={"source": "text", "text": "с телефона"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 201, response.text
        assert (
            await client.post(
                "/api/v1/captures",
                json={"source": "text", "text": "без токена"},
                headers={"Authorization": "Bearer wrong"},
            )
        ).status_code == 401


@pytest.mark.asyncio
async def test_auto_capture_routes_video_link_and_text(database, sign_init_data, monkeypatch):
    public_dns(monkeypatch)
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    async with client_for(app) as client:
        video = await client.post(
            "/api/v1/captures",
            json={"source": "auto", "text": "посмотреть https://www.youtube.com/watch?v=abc123"},
            headers=headers,
        )
        assert video.status_code == 201, video.text
        assert video.json()["source"] == "video"

        link = await client.post(
            "/api/v1/captures",
            json={"source": "auto", "text": "прочти https://example.com/article"},
            headers=headers,
        )
        assert link.status_code == 201, link.text
        assert link.json()["source"] == "link"

        plain = await client.post(
            "/api/v1/captures",
            json={"source": "auto", "text": "купить хлеб"},
            headers=headers,
        )
        assert plain.status_code == 201, plain.text
        assert plain.json()["source"] == "text"

    async with session_scope(database) as session:
        video_capture = await CaptureRepository(session).get(video.json()["id"])
        assert video_capture.payload["url"] == "https://www.youtube.com/watch?v=abc123"
        assert video_capture.payload["text"] == "посмотреть https://www.youtube.com/watch?v=abc123"
        link_capture = await CaptureRepository(session).get(link.json()["id"])
        assert link_capture.payload["url"] == "https://example.com/article"
        assert link_capture.payload["text"] == "прочти https://example.com/article"
        text_capture = await CaptureRepository(session).get(plain.json()["id"])
        assert text_capture.payload["text"] == "купить хлеб"


@pytest.mark.asyncio
async def test_auto_capture_rejects_unsafe_url(database, sign_init_data):
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    async with client_for(app) as client:
        for text in ("http://127.0.0.1:8000/admin", "посмотри http://169.254.169.254/latest/meta-data/"):
            response = await client.post(
                "/api/v1/captures",
                json={"source": "auto", "text": text},
                headers=headers,
            )
            assert response.status_code in (400, 422), (text, response.text)


@pytest.mark.asyncio
async def test_auto_capture_empty_text_requires_text_or_url(
    database, sign_init_data, monkeypatch
):
    public_dns(monkeypatch)
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    async with client_for(app) as client:
        empty = await client.post(
            "/api/v1/captures", json={"source": "auto", "text": "   "}, headers=headers
        )
        assert empty.status_code == 422

        fallback = await client.post(
            "/api/v1/captures",
            json={"source": "auto", "url": "https://example.com/article"},
            headers=headers,
        )
        # URL-only auto payload is treated like the link route.
        assert fallback.status_code == 201
        assert fallback.json()["source"] == "link"
