"""Refresh the bundled device table from Civilian Power's API.

    CP_API_KEY=... python scripts/update_ha_identifiers.py

Writes custom_components/communal_grid/data/ha_identifiers.json from
GET https://api.civilianpower.com/api/v1/ha/identifiers. The API is private
(X-CP-Key), so this is a maintainer step before a release; the integration
itself never calls it. Run it, review the diff, and commit.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

URL = "https://api.civilianpower.com/api/v1/ha/identifiers"
OUT = Path(__file__).resolve().parent.parent / "custom_components" / "communal_grid" / "data" / "ha_identifiers.json"


def main() -> int:
    key = os.environ.get("CP_API_KEY")
    if not key:
        print("Set CP_API_KEY (never commit it).", file=sys.stderr)
        return 2
    req = urllib.request.Request(URL, headers={"X-CP-Key": key, "User-Agent": "communal-grid-ha-maintainer"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.load(resp)
    # Keep only what recognition reads; provenance labels stay private.
    keep = ("integration_domain", "manufacturer", "model", "model_id", "der_slug", "der_category")
    data["identifiers"] = [{k: i.get(k) for k in keep} for i in data.get("identifiers", [])]
    if not data.get("identifiers"):
        print("API returned no identifiers; not overwriting.", file=sys.stderr)
        return 1
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {data['count']} identifiers to {OUT.relative_to(Path.cwd()) if OUT.is_relative_to(Path.cwd()) else OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
