"""Switches for the built-in Exhibit feature, read from the `exhibit` section of config.yaml."""

from __future__ import annotations

from typing import Any

from jiuwenswarm.common.config import get_config

_FALSE_TEXTS = frozenset({"false", "0", "no", "off"})


def _exhibit_section() -> dict[str, Any]:
    """The `exhibit` section of the config, or an empty dict when it is absent or the config can't be read."""
    try:
        section = get_config().get("exhibit")
    except Exception:  # pylint: disable=broad-exception-caught
        return {}
    return section if isinstance(section, dict) else {}


def _switch(key: str) -> bool:
    """A boolean switch of the `exhibit` section; true unless it is set to false."""
    value = _exhibit_section().get(key, True)
    if isinstance(value, str):
        return value.strip().lower() not in _FALSE_TEXTS
    if isinstance(value, (bool, int)):
        return bool(value)
    return True


def exhibit_enabled() -> bool:
    """Whether the Exhibit feature is on (`exhibit.enabled`, default true).

    Returns:
        False only when the config switches the feature off.
    """
    return _switch("enabled")


def exhibit_render_check_enabled() -> bool:
    """Whether show opens a saved page in a headless browser to check it (`exhibit.render_check`, default true).

    Returns:
        False only when the config switches the page check off.
    """
    return _switch("render_check")
