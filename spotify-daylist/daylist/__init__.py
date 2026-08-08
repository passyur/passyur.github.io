"""Track the Spotify daylist title as it changes through the day.

Public surface is deliberately small -- most users want the CLI.  Everything
below is importable for embedding the tracker in something larger.
"""

from __future__ import annotations

__version__ = "1.0.0"

__all__ = [
    "Config",
    "DaylistSnapshot",
    "PollResult",
    "Runner",
    "Segment",
    "__version__",
    "load_config",
]


def __getattr__(name: str):
    """Lazy re-exports, so `import daylist` stays cheap for the CLI."""
    if name in {"Config", "load_config"}:
        from . import config as _config

        return getattr(_config, name)
    if name in {"DaylistSnapshot", "PollResult", "Segment"}:
        from . import models as _models

        return getattr(_models, name)
    if name == "Runner":
        from .runner import Runner

        return Runner
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
