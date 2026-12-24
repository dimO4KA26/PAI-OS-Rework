"""Bot handlers package."""
from app.bot.handlers.callbacks import register_callback_handlers
from app.bot.handlers.commands import register_handlers
from app.bot.handlers.messages import register_message_handlers

__all__ = [
    "register_callback_handlers",
    "register_handlers",
    "register_message_handlers",
]