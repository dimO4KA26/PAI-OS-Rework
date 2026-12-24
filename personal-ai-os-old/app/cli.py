"""CLI commands for Personal AI OS administration."""
from __future__ import annotations

import asyncio
import secrets
from typing import Annotated

import typer
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.engine import get_session_factory, init_db
from app.services.capture_processing import create_device, list_devices, revoke_device

app = typer.Typer(help="Personal AI OS CLI", add_completion=False)

settings = get_settings()


async def _get_session() -> AsyncSession:
    """Get a database session."""
    await init_db()
    factory = get_session_factory()
    return factory()


@app.command()
def devices(
    ctx: typer.Context,
    create: Annotated[bool, typer.Option("--create", "-c", help="Create a new device")] = False,
    list_: Annotated[bool, typer.Option("--list", "-l", help="List all devices")] = False,
    revoke: Annotated[int | None, typer.Option("--revoke", "-r", help="Revoke device by ID")] = None,
    name: Annotated[str | None, typer.Option("--name", "-n", help="Device name (for create)")] = None,
    token: Annotated[str | None, typer.Option("--token", "-t", help="Custom token (for create)")] = None,
) -> None:
    """Manage registered iPhone devices for Quick Capture."""
    if not any([create, list_, revoke is not None]):
        typer.echo(ctx.get_help())
        return

    async def _run():
        session = await _get_session()
        try:
            if list_:
                await _list_devices(session)
            elif create:
                await _create_device(session, name, token)
            elif revoke is not None:
                await _revoke_device(session, revoke)
        finally:
            await session.close()

    asyncio.run(_run())


async def _list_devices(session: AsyncSession) -> None:
    """List all devices for the owner."""
    from app.config import get_settings
    settings = get_settings()
    user_id = settings.OWNER_TELEGRAM_ID

    devices = await list_devices(session, user_id)

    if not devices:
        typer.echo("No devices registered.")
        return

    typer.echo(f"\n{'ID':<4} {'Name':<20} {'Token Prefix':<12} {'Active':<8} {'Last Sync':<20} {'Created':<20}")
    typer.echo("-" * 90)
    for d in devices:
        last_sync = d.last_sync_at.strftime("%Y-%m-%d %H:%M") if d.last_sync_at else "never"
        created = d.created_at.strftime("%Y-%m-%d %H:%M") if d.created_at else "?"
        active = "[OK]" if d.is_active else "[REVOKED]"
        typer.echo(f"{d.id:<4} {d.name:<20} {d.token_prefix:<12} {active:<8} {last_sync:<20} {created:<20}")


async def _create_device(session: AsyncSession, name: str | None, token: str | None) -> None:
    """Create a new device with token."""
    from app.config import get_settings
    settings = get_settings()
    user_id = settings.OWNER_TELEGRAM_ID

    if not name:
        name = typer.prompt("Device name")
    
    if not token:
        token = secrets.token_urlsafe(32)
        typer.echo(f"Generated token: {token}")
    else:
        typer.echo("Using provided token")

    try:
        device = await create_device(session, user_id, name, token)
        await session.commit()
        typer.echo("\n[OK] Device created successfully!")
        typer.echo(f"   ID: {device.id}")
        typer.echo(f"   Name: {device.name}")
        typer.echo(f"   Token: {token}")
        typer.echo(f"   Token Prefix: {device.token_prefix}")
        typer.echo("\n[WARN] Save the token above -- it won't be shown again!")
        typer.echo("   Add it to Shortcuts: device_token.txt")
    except ValueError as e:
        typer.echo(f"[ERROR] Error: {e}", err=True)
        raise typer.Exit(1)


async def _revoke_device(session: AsyncSession, device_id: int) -> None:
    """Revoke a device."""
    from app.config import get_settings
    settings = get_settings()
    user_id = settings.OWNER_TELEGRAM_ID

    confirm = typer.confirm(f"Revoke device #{device_id}? This cannot be undone.")
    if not confirm:
        typer.echo("Cancelled.")
        return

    success = await revoke_device(session, device_id, user_id)
    if success:
        await session.commit()
        typer.echo(f"[OK] Device #{device_id} revoked.")
    else:
        typer.echo("[ERROR] Device not found or access denied.", err=True)
        raise typer.Exit(1)


@app.command()
def backup(
    create: Annotated[bool, typer.Option("--create", "-c", help="Create full backup")] = False,
    list_: Annotated[bool, typer.Option("--list", "-l", help="List backups")] = False,
) -> None:
    """Manage backups."""
    if not any([create, list_]):
        typer.echo("Use --create or --list")
        return

    async def _run():
        session = await _get_session()
        try:
            from app.services.backup import BackupService
            service = BackupService(session)
            
            if list_:
                backups = await service.list_backups()
                if not backups:
                    typer.echo("No backups found.")
                    return
                typer.echo(f"\n{'Name':<40} {'Size':<12} {'Created':<20}")
                typer.echo("-" * 72)
                for b in backups:
                    size_mb = b["size_bytes"] / (1024 * 1024)
                    typer.echo(f"{b['name']:<40} {size_mb:.1f} MB    {b['created_at']:<20}")
            
            if create:
                typer.echo("Creating full backup...")
                path = await service.create_full_backup()
                typer.echo(f"[OK] Full backup created: {path}")
        finally:
            await session.close()

    asyncio.run(_run())


@app.command()
def capture(
    process: Annotated[bool, typer.Option("--process", "-p", help="Process pending captures once")] = False,
    retry: Annotated[str | None, typer.Option("--retry", "-r", help="Retry capture by UUID")] = None,
) -> None:
    """Manage capture processing."""
    if not any([process, retry]):
        typer.echo("Use --process or --retry <uuid>")
        return

    async def _run():
        session = await _get_session()
        try:
            from app.db.repositories.captures import CaptureRepository
            from app.services.capture_processing import CaptureProcessingService
            
            service = CaptureProcessingService(session)
            repo = CaptureRepository(session)
            
            if process:
                from app.config import get_settings
                settings = get_settings()
                user_id = settings.OWNER_TELEGRAM_ID
                
                pending = await repo.get_pending_captures(user_id=user_id, limit=50)
                if not pending:
                    typer.echo("No pending captures.")
                    return
                
                typer.echo(f"Processing {len(pending)} captures...")
                for c in pending:
                    try:
                        await service.process_capture(c.id)
                        await session.commit()
                        typer.echo(f"  [OK] {c.uuid[:8]} ({c.status})")
                    except Exception as e:
                        typer.echo(f"  [ERROR] {c.uuid[:8]}: {e}")
                        await session.rollback()
            
            if retry:
                capture = await repo.get_by_uuid(retry)
                if not capture:
                    typer.echo(f"Capture {retry} not found.", err=True)
                    raise typer.Exit(1)
                
                await service.retry_capture(capture.id)
                await session.commit()
                typer.echo(f"[OK] Retry started for {retry[:8]}")
        finally:
            await session.close()

    asyncio.run(_run())


@app.command()
def migrate() -> None:
    """Run database migrations."""
    async def _run():
        from app.db.engine import init_db as init_db_engine
        from app.db.migrations import run_migrations
        
        engine, _ = await init_db_engine()
        version = await run_migrations(engine)
        typer.echo(f"[OK] Migrations complete. Schema version: {version}")
        await engine.dispose()

    asyncio.run(_run())


if __name__ == "__main__":
    app()