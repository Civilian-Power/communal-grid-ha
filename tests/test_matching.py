"""Tests for the Home Assistant-free modules: device recognition and online
program matching. Run with `python -m pytest tests` (needs only pytest).

The modules are loaded by file path so the package __init__ (which imports
Home Assistant) is never imported.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parent.parent / "custom_components" / "communal_grid"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"cg_{name}", PKG / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


hid = _load("ha_identifiers")
pm = _load("program_matcher")


def _table(*rows):
    return hid.IdentifierTable([hid.Identifier(*r) for r in rows])


# ── recognition ─────────────────────────────────────────────────────────────

def test_bundled_table_loads_and_knows_the_kp125m():
    table = hid.IdentifierTable.load()
    assert len(table.identifiers) > 0
    hits = table.resolve("tplink", "TP-Link", "KP125M", None)
    assert [h.der_slug for h in hits] == ["tp-link-kasa-smart-plug-kp125m"]


def test_bundled_table_resolves_one_string_to_a_range():
    hits = hid.IdentifierTable.load().resolve("nest", "Google", "Thermostat", None)
    assert len(hits) > 1 and all(h.der_category == "thermostat" for h in hits)


def test_resolve_is_case_and_space_insensitive_but_domain_exact():
    t = _table(("ecobee", "ecobee", "ecobee4 Smart Thermostat", None, "ecobee4", "thermostat"))
    assert [h.der_slug for h in t.resolve("ecobee", " ECOBEE ", "ecobee4 smart thermostat ", None)] == ["ecobee4"]
    assert t.resolve("homekit_controller", "ecobee", "ecobee4 Smart Thermostat", None) == []
    assert t.resolve(None, "ecobee", "x") == [] and t.resolve("ecobee", None, "x") == []


def test_exact_model_id_wins_and_blank_model_id_is_a_wildcard():
    t = _table(
        ("tplink", "TP-Link", "KP125M", "KP125M(US)", "exact", "smart_plug"),
        ("tplink", "TP-Link", "KP125M", None, "any", "smart_plug"),
    )
    assert [h.der_slug for h in t.resolve("tplink", "TP-Link", "KP125M", "kp125m(us)")] == ["exact"]
    assert [h.der_slug for h in t.resolve("tplink", "TP-Link", "KP125M", "other")] == ["any"]
    assert [h.der_slug for h in t.resolve("tplink", "TP-Link", "KP125M", None)] == ["any"]


# ── online matching ─────────────────────────────────────────────────────────

class _Resp:
    def __init__(self, status, body):
        self.status, self._body = status, body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self, content_type=None):
        return self._body


class FakeSession:
    """Answers /v1/eligibility and /v1/matches from a per-slug script."""

    def __init__(self, programs_by_slug, fail=False):
        self.programs_by_slug, self.fail, self.calls = programs_by_slug, fail, []

    def post(self, url, json=None, headers=None):
        self.calls.append((url, json, headers))
        if self.fail:
            raise OSError("network down")
        slug = json["device_slug"]
        if slug == "unknown":
            return _Resp(404, {"error": "device_not_found"})
        programs = self.programs_by_slug.get(slug, [])
        if url.endswith("/v1/eligibility"):
            return _Resp(200, {"check_id": "chk_1", "has_matches": bool(programs),
                               "match_count": len(programs), "device": {"slug": slug, "category": "battery"}})
        return _Resp(200, {"check_id": json["check_id"], "device": {"slug": slug, "category": "battery"},
                           "programs": programs, "more_count": 0, "see_all_url": None})


def _program(slug, types=("bill_credit",)):
    return {"slug": slug, "name": slug.title(), "operator": "Op", "logo_url": None, "summary": "S",
            "payment_types": list(types), "device_category": "battery",
            "enroll_url": f"https://matcher.civilianpower.com/e/{slug}"}


def test_fetch_sends_only_zip_and_slug_and_skips_no_match_and_unknown():
    s = FakeSession({"powerwall-3": [_program("battery-rewards")]})
    out = asyncio.run(pm.fetch_matches(s, "pk_live_x", "94040", ["powerwall-3", "no-programs", "unknown"], "1.1.0"))
    assert list(out) == ["powerwall-3"]
    sent = [c[1] for c in s.calls]
    assert all(set(b) <= {"zip", "device_slug", "surface", "platform", "sdk_version", "check_id"} for b in sent)
    assert all(b["platform"] == "homeassistant" for b in sent)
    assert all(c[2]["X-PM-App-Id"] == pm.APP_ID for c in s.calls)
    # eligibility for all three; matches only where there were programs
    assert sum(c[0].endswith("/v1/matches") for c in s.calls) == 1


def test_fetch_raises_when_gateway_unreachable():
    with pytest.raises(pm.ProgramMatcherError):
        asyncio.run(pm.fetch_matches(FakeSession({}, fail=True), "k", "94040", ["a"], "1.1.0"))


def test_fetch_caps_devices():
    s = FakeSession({})
    asyncio.run(pm.fetch_matches(s, "k", "94040", [f"d{i:02}" for i in range(50)], "1.1.0"))
    assert len(s.calls) == pm.MAX_DEVICES


def test_program_list_groups_devices_per_program_in_card_shape():
    by_slug = {
        "nest-a": {"device": {"category": "thermostat"}, "programs": [_program("rush-hour", ("per_event",))]},
        "nest-b": {"device": {"category": "thermostat"}, "programs": [_program("rush-hour", ("per_event",))]},
        "pw3": {"device": {"category": "battery"}, "programs": [_program("battery-rewards")]},
    }
    devices = [
        {"device_id": "d1", "name": "Hall", "manufacturer": "Google", "model": "Thermostat",
         "ders": [{"slug": "nest-a", "category": "thermostat"}, {"slug": "nest-b", "category": "thermostat"}],
         "current_power_w": None, "estimated_annual_kwh": None},
        {"device_id": "d2", "name": "Powerwall", "manufacturer": "Tesla", "model": "Powerwall 3",
         "ders": [{"slug": "pw3", "category": "battery"}], "current_power_w": 500.0, "estimated_annual_kwh": 4380.0},
    ]
    progs = {p["id"]: p for p in pm.build_program_list(by_slug, devices)}
    # one thermostat listed once, though two of its directory entries matched
    assert progs["rush-hour"]["matching_device_count"] == 1
    assert progs["rush-hour"]["reward"]["description"] == "Pays by per event"
    assert progs["battery-rewards"]["total_matching_power_w"] == 500.0
    for p in progs.values():
        assert {"id", "name", "provider", "enrollment_url", "learn_more", "reward", "matching_devices"} <= set(p)
        assert "_seen" not in p
