"""Bot package."""
from app.bot.handlers.commands import register_handlers
from app.bot.loader import bot, dp
from app.bot.middlewares.auth import AuthMiddleware

__all__ = [
    "AuthMiddleware",
    "bot",
    "dp",
    "register_handlers",
]