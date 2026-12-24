"""Personal AI OS backend application."""


def __getattr__(name: str) -> str:
    if name == "__version__":
        from app._version import __version__

        return __version__
    raise AttributeError(name)
