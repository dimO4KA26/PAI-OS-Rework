import asyncio
from app.db.engine import init_db, get_session_factory
from app.db.repositories.captures import CaptureRepository
from app.config import get_settings

async def main():
    await init_db()
    settings = get_settings()
    user_id = settings.OWNER_TELEGRAM_ID
    async with get_session_factory()() as session:
        repo = CaptureRepository(session)
        captures = await repo.get_pending_captures(user_id=user_id)
        for c in captures:
            print(f"UUID: {c.uuid}, Status: {c.status}, User: {c.user_id}")

asyncio.run(main())