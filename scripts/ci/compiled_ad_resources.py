"""Compare compiled AdMob resource configurations to the canonical app catalog."""
from __future__ import annotations

import json
from pathlib import Path

from admob_inventory_common import (
    AD_UNIT_ID_PATTERN, ALIAS_RESOURCE_UNITS, APP_ID_PATTERN,
    GOOGLE_TEST_PREFIX, OBSOLETE_PLACEMENTS, PRIMARY_AD_UNITS,
)

ROOT = Path(__file__).resolve().parents[2]
AD_RESOURCE_FIELDS = frozenset(
    {"admob_app_id"} | {name for name, _ in PRIMARY_AD_UNITS.values()}
    | set(ALIAS_RESOURCE_UNITS) | set(OBSOLETE_PLACEMENTS)
)


def expected_ad_resources(flavor: str, catalog_path: Path = ROOT / ".ci/apps.json") -> dict[str, str]:
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    if not isinstance(catalog, list):
        raise ValueError("invalid AdMob catalog")
    matches = [app for app in catalog if isinstance(app, dict) and app.get("flavor") == flavor]
    if len(matches) != 1:
        raise ValueError("missing or duplicate AdMob catalog flavor")
    app = matches[0]
    app_id = app.get("admob_app_id")
    units = app.get("ad_units")
    if not isinstance(app_id, str) or not APP_ID_PATTERN.fullmatch(app_id):
        raise ValueError("invalid catalog AdMob app ID")
    if app_id.startswith(GOOGLE_TEST_PREFIX):
        raise ValueError("test AdMob app ID in release catalog")
    if not isinstance(units, dict) or set(units) != set(PRIMARY_AD_UNITS):
        raise ValueError("invalid catalog AdMob unit inventory")
    publisher = app_id.split("~", 1)[0]
    for unit in units.values():
        if (not isinstance(unit, str) or not AD_UNIT_ID_PATTERN.fullmatch(unit)
                or unit.split("/", 1)[0] != publisher or unit.startswith(GOOGLE_TEST_PREFIX)):
            raise ValueError("invalid catalog AdMob unit ID")
    return {
        "admob_app_id": app_id,
        **{resource: units[key] for key, (resource, _) in PRIMARY_AD_UNITS.items()},
        **{resource: units[key] for resource, key in ALIAS_RESOURCE_UNITS.items()},
    }


def validate_ad_resources(records: dict[str, list[tuple[str, str | None]]],
                          expected: dict[str, str]) -> dict[str, str]:
    """Require one default and matching literal IDs in every decoded configuration."""
    for field in OBSOLETE_PLACEMENTS:
        if field in records:
            raise ValueError(f"obsolete compiled AdMob resource: {field}")
    for field, wanted in expected.items():
        entries = records.get(field, [])
        configs = [config for config, _ in entries]
        if configs.count("") != 1 or len(configs) != len(set(configs)):
            raise ValueError(f"missing or duplicate compiled AdMob configuration: {field}")
        if any(config == "unknown" or value != wanted for config, value in entries):
            raise ValueError(f"compiled AdMob resource differs from catalog: {field}")
    return {field: "verified" for field in expected}
