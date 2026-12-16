"""Recognize Home Assistant devices as entries in Civilian Power's device directory.

Home Assistant identifies a device by the strings its integration writes to the
device registry: (integration domain, manufacturer, model, model_id).
data/ha_identifiers.json maps those tuples to directory devices ("DERs"). It is
a snapshot of Civilian Power's GET /api/v1/ha/identifiers, so recognition works
with no network access; refresh it with scripts/update_ha_identifiers.py.

Resolution mirrors the API's, most specific first:
  1. exact domain + manufacturer + model + model_id
  2. an identifier recorded without a model_id matches any model_id
Manufacturer and model compare case-insensitively with surrounding whitespace
trimmed; the domain compares exactly. One tuple can resolve to several devices
when an integration reports one string for a whole range (Nest's "Thermostat").

No Home Assistant imports here, so the logic is testable on its own.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PATH = Path(__file__).parent / "data" / "ha_identifiers.json"


@dataclass(frozen=True)
class Identifier:
    integration_domain: str
    manufacturer: str
    model: str | None
    model_id: str | None
    der_slug: str
    der_category: str


def _n(s: str | None) -> str:
    return (s or "").strip().casefold()


class IdentifierTable:
    """The bundled tuple → directory-device table."""

    def __init__(self, identifiers: list[Identifier], generated_at: str | None = None) -> None:
        self.identifiers = identifiers
        self.generated_at = generated_at
        self._by_key: dict[tuple[str, str, str], list[Identifier]] = {}
        for i in identifiers:
            self._by_key.setdefault((i.integration_domain, _n(i.manufacturer), _n(i.model)), []).append(i)

    @classmethod
    def load(cls, path: Path = DEFAULT_PATH) -> "IdentifierTable":
        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            [Identifier(
                integration_domain=r["integration_domain"], manufacturer=r["manufacturer"],
                model=r.get("model"), model_id=r.get("model_id"),
                der_slug=r["der_slug"], der_category=r["der_category"],
            ) for r in raw.get("identifiers", [])],
            raw.get("generated_at"),
        )

    def resolve(self, domain: str | None, manufacturer: str | None,
                model: str | None, model_id: str | None = None) -> list[Identifier]:
        """The directory devices one HA device matches; empty when unknown."""
        if not domain or not manufacturer:
            return []
        base = self._by_key.get((domain, _n(manufacturer), _n(model)), [])
        exact = [i for i in base if _n(i.model_id) == _n(model_id)]
        if exact:
            return exact
        return [i for i in base if i.model_id is None]
