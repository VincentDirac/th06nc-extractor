"""Shared exception types."""

from __future__ import annotations


class Th06Error(Exception):
    """Base class for expected, user-facing errors."""


class ConfigError(Th06Error):
    """Raised when configuration values are invalid."""


class DiscoveryError(Th06Error):
    """Raised when the selected game directory cannot be used."""


class PipelineCancelled(Th06Error):
    """Raised when a running pipeline is cancelled by the user."""
