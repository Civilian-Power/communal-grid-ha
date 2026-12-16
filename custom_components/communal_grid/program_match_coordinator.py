"""Coordinator for online program matching (Civilian Power Program Matcher).

Runs every PROGRAM_MATCH_INTERVAL, and again whenever device discovery finds a
different set of directory devices. When the gateway can't be reached the
update fails, the last good answer is kept while it is still fresh, and the VPP
Matches sensor falls back to the bundled registry.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN, PROGRAM_MATCH_INTERVAL, PROGRAM_MATCH_MAX_AGE, VERSION
from .device_discovery_coordinator import DeviceDiscoveryCoordinator
from .program_matcher import (
    ProgramMatcherError,
    build_program_list,
    fetch_matches,
    see_all_url,
)

_LOGGER = logging.getLogger(__name__)


def _slugs(discovery_data: dict[str, Any] | None) -> list[str]:
    devices = (discovery_data or {}).get("recognized_devices", [])
    return sorted({der["slug"] for d in devices for der in d.get("ders", [])})


class ProgramMatchCoordinator(DataUpdateCoordinator[dict[str, Any] | None]):
    """Fetches programs for this home's recognized devices from the gateway."""

    def __init__(self, hass: HomeAssistant, discovery: DeviceDiscoveryCoordinator,
                 zip_code: str, publishable_key: str) -> None:
        super().__init__(hass, _LOGGER, name=f"{DOMAIN}_program_match",
                         update_interval=PROGRAM_MATCH_INTERVAL)
        self._discovery = discovery
        self._zip = zip_code
        self._key = publishable_key
        self._last_slugs: list[str] | None = None

    @callback
    def async_watch_discovery(self) -> Any:
        """Refresh when discovery finds a different set of directory devices.
        Returns the unsubscribe callback."""
        @callback
        def _changed() -> None:
            if _slugs(self._discovery.data) != self._last_slugs:
                self.hass.async_create_task(self.async_request_refresh())
        return self._discovery.async_add_listener(_changed)

    async def _async_update_data(self) -> dict[str, Any] | None:
        devices = (self._discovery.data or {}).get("recognized_devices", [])
        slugs = _slugs(self._discovery.data)
        self._last_slugs = slugs
        now = datetime.now(timezone.utc)
        if not slugs:
            return {"programs": [], "see_all_url": None, "checked_at": now.isoformat(),
                    "zip": self._zip, "device_count": 0}
        try:
            by_slug = await fetch_matches(async_get_clientsession(self.hass), self._key,
                                          self._zip, slugs, VERSION)
        except ProgramMatcherError as err:
            stale = self.data is None or now - datetime.fromisoformat(self.data["checked_at"]) > PROGRAM_MATCH_MAX_AGE
            if stale:
                # Enroll links expire after 24 h; drop old answers so the
                # sensor falls back to the bundled registry.
                self.data = None
            raise UpdateFailed(f"Program Matcher unavailable: {err}") from err
        return {
            "programs": build_program_list(by_slug, devices),
            "see_all_url": see_all_url(by_slug),
            "checked_at": now.isoformat(),
            "zip": self._zip,
            "device_count": len(slugs),
        }
