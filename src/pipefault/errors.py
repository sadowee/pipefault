"""Errors this package raises on purpose."""

from __future__ import annotations


class PipefaultError(Exception):
    """Base class for every deliberate error."""


class ConfigError(PipefaultError):
    """The configuration, or the input it points to, cannot produce a valid run."""

    def __init__(self, message: str, path: str | None = None, *, multiline: bool = False) -> None:
        super().__init__(f"{path}: {message}" if path else message)
        self.message = message
        self.path = path
        self.multiline = multiline
        """False if a line break in the message can only come from a name in the user's data."""


class BadReturnError(PipefaultError):
    """The user's transformation returned something other than a supported dataframe."""


class EngineError(PipefaultError):
    """The engine itself failed, so nothing was learned about the pipeline. Never holds data."""


class PipelineError(PipefaultError):
    """The user's transformation fails on clean input. Never holds the text of its exception."""

    def __init__(self, message: str, engine: str | None = None) -> None:
        super().__init__(message)
        self.engine = engine
        """The engine that the transformation seems to be written for, if it is another one."""
