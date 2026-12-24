"""Atomic capture/video workers, scheduler and lifespan tests."""

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.core.paths import CapturePathError
from app.core.time import UTC, utc_now
from app.db import Capture, Entry, Setting, session_scope
from app.db.repositories import CaptureRepository, EntryRepository, UserRepository
from app.main import create_app
from app.workers import CaptureWorker, Scheduler, VideoWorker, WorkerManager
from app.workers.scheduler import SCHEDULER_MARKER_KEY
from app.workers.video_worker import inspect_video_file


async def create_captures(database, sources):
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        captures = []
        for source, payload in sources:
            capture = await CaptureRepository(session).create(user.id, source, payload)
            captures.append(capture.id)
        return captures


async def claim(database, video):
    async with session_scope(database) as session:
        capture = await CaptureRepository(session).claim_next(video=video)
        return capture.id if capture else None


async def get_capture(database, capture_id):
    async with session_scope(database) as session:
        return await session.get(Capture, capture_id)


@pytest.mark.asyncio
async def test_atomic_claim_is_unique_and_filters_video(database):
    ids = await create_captures(
        database,
        [("text", {}), ("video", {}), ("link", {}), ("photo", {}), ("video", {}), ("voice", {})],
    )
    results = await asyncio.gather(*(claim(database, False) for _ in range(8)))
    assert {value for value in results if value is not None} == {ids[0], ids[2], ids[3], ids[5]}
    assert results.count(None) == 4
    video = await asyncio.gather(*(claim(database, True) for _ in range(4)))
    assert {value for value in video if value is not None} == {ids[1], ids[4]}
    assert video.count(None) == 2
    for capture_id in ids:
        capture = await get_capture(database, capture_id)
        assert capture.status == "processing" and capture.attempts == 1
        assert capture.started_at.tzinfo is UTC


@pytest.mark.asyncio
async def test_capture_worker_ignores_video_and_saves_entry(database):
    ids = await create_captures(database, [("video", {}), ("text", {"text": "hello"})])
    worker = CaptureWorker(database)
    assert await worker.run_once() == ids[1]
    assert await worker.run_once() is None
    capture = await get_capture(database, ids[1])
    assert capture.status == "done" and capture.finished_at is not None
    assert capture.payload["result"]["kind"] == "entry"
    async with session_scope(database) as session:
        entry = await session.scalar(select(Entry).where(Entry.capture_id == ids[1]))
        assert entry.title == entry.content == "hello"
    assert (await get_capture(database, ids[0])).status == "pending"


@pytest.mark.asyncio
async def test_capture_failure_rolls_back_output_and_masks_error(database):
    ids = await create_captures(database, [("text", {"text": "hello"})])

    async def processor(capture, session):
        await EntryRepository(session).create(capture.user_id, title="must roll back")
        raise ValueError("token=private-value")

    worker = CaptureWorker(database, processor)
    assert await worker.run_once() == ids[0]
    capture = await get_capture(database, ids[0])
    assert capture.status == "failed"
    assert "private-value" not in capture.error
    assert "[REDACTED]" in capture.error
    async with session_scope(database) as session:
        assert (await session.scalars(select(Entry))).all() == []


@pytest.mark.asyncio
async def test_cancelled_capture_is_released_for_next_worker(database):
    ids = await create_captures(database, [("text", {"text": "hello"})])
    started = asyncio.Event()

    async def processor(capture, session):
        started.set()
        await asyncio.Event().wait()

    worker = CaptureWorker(database, processor)
    task = asyncio.create_task(worker.run_once())
    await asyncio.wait_for(started.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    capture = await get_capture(database, ids[0])
    assert capture.status == "pending" and capture.started_at is None and capture.attempts == 1


@pytest.mark.asyncio
async def test_video_worker_uses_one_slot_threads_and_cleans_temp_files(
    database, tmp_path, monkeypatch, capture_paths
):
    root = capture_paths[0]
    first = root / "first.mp4"
    second = root / "second.mp4"
    outside = tmp_path / "keep.mp4"
    for path in (first, second, outside):
        path.write_bytes(b"video")
    ids = await create_captures(
        database,
        [
            ("video", {"file_path": str(first), "temporary_files": [str(outside), {}]}),
            ("video", {"file_path": str(second)}),
            ("text", {"text": "not video"}),
        ],
    )
    active = 0
    peak = 0
    started = asyncio.Event()
    release = asyncio.Event()
    threads = []
    original_to_thread = asyncio.to_thread

    async def tracked_to_thread(function, *args, **kwargs):
        threads.append(function.__name__)
        return await original_to_thread(function, *args, **kwargs)

    monkeypatch.setattr("app.workers.video_worker.asyncio.to_thread", tracked_to_thread)

    async def processor(capture, session):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        started.set()
        await release.wait()
        active -= 1
        return {"processed": capture.id}

    worker = VideoWorker(database, processor, temp_dir=root)
    one = asyncio.create_task(worker.run_once())
    await asyncio.wait_for(started.wait(), timeout=2)
    two = asyncio.create_task(worker.run_once())
    await asyncio.sleep(0.05)
    assert active == peak == 1
    release.set()
    results = await asyncio.gather(one, two)
    assert set(results) == set(ids[:2])
    assert "stat" in threads and "_remove_temporary_file" in threads
    assert not first.exists() and not second.exists() and outside.exists()
    assert (await get_capture(database, ids[2])).status == "pending"
    for capture_id in ids[:2]:
        capture = await get_capture(database, capture_id)
        assert capture.status == "done" and capture.payload["result"]["processed"] == capture_id


@pytest.mark.asyncio
async def test_video_concurrency_must_be_one(database):
    with pytest.raises(ValueError, match="VIDEO_CONCURRENCY"):
        VideoWorker(database, concurrency=2)


@pytest.mark.asyncio
async def test_link_video_and_photo_reject_missing_url(database):
    ids = await create_captures(
        database,
        [("link", {"url": None}), ("video", {"url": None}), ("photo", {"images": [{"url": None}]})],
    )
    assert await CaptureWorker(database).run_once() == ids[0]
    assert await VideoWorker(database).run_once() == ids[1]
    assert await CaptureWorker(database).run_once() == ids[2]
    for capture_id in ids:
        capture = await get_capture(database, capture_id)
        assert capture.status == "failed" and "URL is required" in capture.error


@pytest.mark.asyncio
async def test_video_default_processor_saves_metadata(database, capture_paths):
    path = capture_paths[1] / "video.mp4"
    path.write_bytes(b"video")
    ids = await create_captures(database, [("video", {"file_path": str(path), "title": "Clip"})])
    assert await VideoWorker(database).run_once() == ids[0]
    capture = await get_capture(database, ids[0])
    assert capture.status == "done" and capture.payload["result"]["file_size"] == 5
    async with session_scope(database) as session:
        entry = await session.scalar(select(Entry).where(Entry.capture_id == ids[0]))
        assert entry.title == "Clip" and entry.kind == "video"


@pytest.mark.asyncio
async def test_video_worker_rejects_outside_path_before_stat(database, tmp_path, capture_paths):
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"private")
    ids = await create_captures(database, [("video", {"file_path": str(outside)})])
    called = []

    async def processor(capture, session):
        called.append(capture.id)

    worker = VideoWorker(database, processor, temp_dir=capture_paths[0])
    assert await worker.run_once() == ids[0]
    capture = await get_capture(database, ids[0])
    assert capture.status == "failed" and "outside allowed" in capture.error
    assert called == [] and outside.read_bytes() == b"private"
    with pytest.raises(CapturePathError):
        await inspect_video_file(str(outside))


@pytest.mark.asyncio
async def test_video_worker_rejects_symlink_escape(database, tmp_path, capture_paths):
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"private")
    link = capture_paths[0] / "link.mp4"
    link.symlink_to(outside)
    ids = await create_captures(database, [("video", {"file_path": str(link)})])
    assert await VideoWorker(database).run_once() == ids[0]
    capture = await get_capture(database, ids[0])
    assert capture.status == "failed" and "outside allowed" in capture.error
    assert outside.read_bytes() == b"private"


@pytest.mark.asyncio
async def test_stale_processing_captures_are_requeued_by_timeout(database, fixed_now):
    ids = await create_captures(
        database, [("text", {}), ("video", {}), ("photo", {}), ("voice", {}), ("text", {})]
    )
    async with session_scope(database) as session:
        stale, fresh, pending, done, missing = [await session.get(Capture, value) for value in ids]
        stale.status = "processing"
        stale.started_at = fixed_now - timedelta(seconds=61)
        stale.attempts = 2
        fresh.status = "processing"
        fresh.started_at = fixed_now - timedelta(seconds=59)
        done.status = "done"
        done.started_at = fixed_now - timedelta(days=1)
        missing.status = "processing"
        missing.started_at = None
        missing.attempts = 1
        pending.status = "pending"
    async with session_scope(database) as session:
        assert await CaptureRepository(session).reset_stale_processing(60, now=fixed_now) == 2
    stale = await get_capture(database, ids[0])
    assert stale.status == "pending" and stale.started_at is None and stale.attempts == 2
    assert (await get_capture(database, ids[1])).status == "processing"
    assert (await get_capture(database, ids[2])).status == "pending"
    assert (await get_capture(database, ids[3])).status == "done"
    assert (await get_capture(database, ids[4])).status == "pending"


@pytest.mark.asyncio
async def test_stale_recovery_protects_new_claim_attempt(database, fixed_now):
    ids = await create_captures(database, [("text", {})])
    assert await claim(database, False) == ids[0]
    async with session_scope(database) as session:
        capture = await session.get(Capture, ids[0])
        capture.started_at = fixed_now - timedelta(seconds=120)
    async with session_scope(database) as session:
        assert await CaptureRepository(session).reset_stale_processing(60, now=fixed_now) == 1
    assert await claim(database, False) == ids[0]
    async with session_scope(database) as session:
        assert not await CaptureRepository(session).mark_done(ids[0], {}, expected_attempts=1)
        assert await CaptureRepository(session).mark_done(ids[0], {}, expected_attempts=2)
    assert (await get_capture(database, ids[0])).status == "done"


@pytest.mark.asyncio
async def test_manager_recovery_runs_at_startup(database, monkeypatch):
    ids = await create_captures(database, [("text", {})])
    async with session_scope(database) as session:
        capture = await session.get(Capture, ids[0])
        capture.status = "processing"
        capture.started_at = utc_now() - timedelta(seconds=120)
    monkeypatch.setattr(WorkerManager, "start", lambda self: None)
    app = create_app(Settings(capture_processing_timeout_seconds=60), database)
    async with app.router.lifespan_context(app):
        capture = await get_capture(database, ids[0])
        assert capture.status == "pending" and capture.started_at is None
        assert "recover_stale_captures" in app.state.worker_manager.scheduler.jobs


@pytest.mark.asyncio
async def test_scheduler_persists_marker_and_runs_at_sixty_seconds(database):
    now = utc_now()
    calls = []

    async def job():
        calls.append("tick")

    scheduler = Scheduler(database, tick_seconds=60, clock=lambda: now)
    scheduler.register("test", job)
    assert await scheduler.run_once() is True
    assert await scheduler.run_once() is False
    now += timedelta(seconds=59)
    assert await scheduler.run_once() is False
    now += timedelta(seconds=1)
    assert await scheduler.run_once() is True
    assert calls == ["tick", "tick"]
    async with session_scope(database) as session:
        marker = await session.get(Setting, SCHEDULER_MARKER_KEY)
        assert marker.value == now.isoformat()
    restarted = Scheduler(database, tick_seconds=60, clock=lambda: now)
    assert await restarted.run_once() is False


@pytest.mark.asyncio
async def test_concurrent_scheduler_instances_share_atomic_marker(database):
    now = utc_now()
    calls = []

    async def job():
        calls.append("tick")

    schedulers = [Scheduler(database, clock=lambda: now) for _ in range(3)]
    for scheduler in schedulers:
        scheduler.register("test", job)
    results = await asyncio.gather(*(scheduler.run_once() for scheduler in schedulers))
    assert results.count(True) == 1 and len(calls) == 1


@pytest.mark.asyncio
async def test_lifespan_starts_workers_and_scheduler_and_stops_cleanly(database):
    app = create_app(Settings(), database)
    async with app.router.lifespan_context(app):
        manager = app.state.worker_manager
        assert {task.get_name() for task in manager.tasks} == {
            "capture_worker",
            "video_worker",
            "scheduler",
        }
        assert manager.video_worker.semaphore._value == 1
        assert manager.scheduler.tick_seconds == 60
        event = asyncio.Event()

        async def job():
            event.set()

        manager.scheduler.register("test", job)
        await asyncio.wait_for(event.wait(), timeout=2)
        async with asyncio.timeout(2):
            while manager.scheduler.last_run_at is None:
                await asyncio.sleep(0.01)
        assert manager.scheduler.last_run_at is not None
    assert manager.tasks == [] and app.state.ai_router.client.is_closed
