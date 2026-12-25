"""Errors this package raises on purpose."""

from __future__ import annotations


class PipefaultError(Exception):
    """Base class for every deliberate error."""


class ConfigError(PipefaultError):
    """The configuration, or the input it points to, cannot produce a valid run."""

    def __init__(self, message: str, path: str | None = None) -> None:
        super().__init__(f"{path}: {message}" if path else message)
        self.message = message
        self.path = path


class BadReturnError(PipefaultError):
    """The user's transformation returned something other than a supported dataframe."""


class EngineError(PipefaultError):
    """The engine itself failed, so nothing was learned about the pipeline. Never holds data."""
