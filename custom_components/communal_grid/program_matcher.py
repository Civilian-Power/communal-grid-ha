"""Online program matching through Civilian Power's Program Matcher gateway.

For each directory device recognized in this home, ask the public gateway
(https://matcher.civilianpower.com) which programs at the home's ZIP code pay
for it: POST /v1/eligibility, then POST /v1/matches when there are any. Only
the ZIP code and directory device slugs leave the house; device names, areas,
serials and the HA location never do.

The gateway returns at most 3 programs per device, each with a tracked
enroll link that stays valid for 24 hours, so results are refreshed well
inside that window.

No Home Assistant imports here; the caller passes an aiohttp session.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

_LOGGER = logging.getLogger(__name__)

GATEWAY_URL = "https://matcher.civilianpower.com"
APP_ID = "io.homeassistant.communal_grid"
PLATFORM = "homeassistant"
SURFACE = "widget"
TIMEOUT_S = 15
# Each device costs two gateway calls, and every install shares one key's
# rate limit; a home with more recognized devices than this is checked for
# the first ones (sorted by slug) only.
MAX_DEVICES = 20


class ProgramMatcherError(Exception):
    """The gateway could not be reached or refused the request."""


async def _post(session: Any, key: str, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    headers = {"X-PM-Key": key, "X-PM-App-Id": APP_ID, "Content-Type": "application/json"}
    try:
        async with asyncio.timeout(TIMEOUT_S):
            async with session.post(f"{GATEWAY_URL}{path}", json=body, headers=headers) as resp:
                data = await resp.json(content_type=None)
                return resp.status, data if isinstance(data, dict) else {}
    except (TimeoutError, OSError, ValueError) as err:
        raise ProgramMatcherError(f"{path}: {err}") from err
    except Exception as err:  # aiohttp.ClientError and friends
        raise ProgramMatcherError(f"{path}: {err}") from err


async def matches_for_device(session: Any, key: str, zip_code: str, der_slug: str,
                             sdk_version: str) -> dict[str, Any] | None:
    """The gateway's /v1/matches answer for one device, or None when no
    program at this ZIP takes it (or the directory doesn't know the slug)."""
    body = {"zip": zip_code, "device_slug": der_slug, "surface": SURFACE,
            "platform": PLATFORM, "sdk_version": sdk_version}
    status, elig = await _post(session, key, "/v1/eligibility", body)
    if status == 404:
        return None
    if status != 200:
        raise ProgramMatcherError(f"eligibility {status}: {elig.get('error')}")
    if not elig.get("has_matches"):
        return None
    status, matches = await _post(session, key, "/v1/matches", {**body, "check_id": elig["check_id"]})
    if status != 200:
        raise ProgramMatcherError(f"matches {status}: {matches.get('error')}")
    return matches


async def fetch_matches(session: Any, key: str, zip_code: str, der_slugs: list[str],
                        sdk_version: str) -> dict[str, dict[str, Any]]:
    """/v1/matches answers keyed by device slug, for devices with any match."""
    out: dict[str, dict[str, Any]] = {}
    for slug in sorted(set(der_slugs))[:MAX_DEVICES]:
        result = await matches_for_device(session, key, zip_code, slug, sdk_version)
        if result:
            out[slug] = result
    return out


def _payment_description(types: list[str]) -> str | None:
    if not types:
        return None
    return "Pays by " + ", ".join(t.replace("_", " ") for t in types)


def build_program_list(by_slug: dict[str, dict[str, Any]],
                       devices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn per-device gateway answers into one entry per program, listing the
    home's devices that program takes. Same shape as the bundled-registry
    matches, so the dashboard card renders either."""
    devices_by_slug: dict[str, list[dict[str, Any]]] = {}
    for d in devices:
        for der in d.get("ders", []):
            devices_by_slug.setdefault(der["slug"], []).append(d)

    programs: dict[str, dict[str, Any]] = {}
    for der_slug, answer in sorted(by_slug.items()):
        for p in answer.get("programs", []):
            entry = programs.setdefault(p["slug"], {
                "id": p["slug"],
                "name": p.get("name"),
                "provider": p.get("operator"),
                "description": p.get("summary"),
                "logo_url": p.get("logo_url"),
                "enrollment_url": p.get("enroll_url"),
                "learn_more": None,
                "management_url": None,
                "reward": {"payment_types": p.get("payment_types") or [],
                           "description": _payment_description(p.get("payment_types") or [])},
                "matching_devices": [],
                "_seen": set(),
                "source": "civilian_power",
            })
            for d in devices_by_slug.get(der_slug, []):
                if d["device_id"] in entry["_seen"]:
                    continue
                entry["_seen"].add(d["device_id"])
                entry["matching_devices"].append({
                    "name": d.get("name"),
                    "manufacturer": d.get("manufacturer"),
                    "model": d.get("model"),
                    "der_type": p.get("device_category") or answer.get("device", {}).get("category"),
                    "der_slug": der_slug,
                    "current_power_w": d.get("current_power_w") or 0.0,
                    "estimated_annual_kwh": d.get("estimated_annual_kwh") or 0.0,
                    "notes": None,
                })

    out = []
    for entry in programs.values():
        entry.pop("_seen")
        devs = entry["matching_devices"]
        entry["matching_device_count"] = len(devs)
        entry["total_matching_power_w"] = round(sum(d["current_power_w"] for d in devs), 1)
        entry["total_matching_annual_kwh"] = round(sum(d["estimated_annual_kwh"] for d in devs), 1)
        out.append(entry)
    return sorted(out, key=lambda e: (-e["matching_device_count"], e["name"] or ""))


def see_all_url(by_slug: dict[str, dict[str, Any]]) -> str | None:
    """The gateway's "see every program at this ZIP" link, when any device had
    more matches than the three it returns."""
    for answer in by_slug.values():
        if answer.get("see_all_url"):
            return answer["see_all_url"]
    return None
