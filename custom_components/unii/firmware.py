"""Parse the stable UNii Manager release catalog."""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

MAX_AGE = timedelta(days=7)
_VERSION = re.compile(r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}")


def valid_version(value: object) -> bool:
    """Reject ambiguous versions and the library's unknown-version fallback."""
    return (
        isinstance(value, str) and value != "0.0.0" and bool(_VERSION.fullmatch(value))
    )


@dataclass(frozen=True)
class Firmware:
    """The panel's installed version always comes from the live integration."""

    latest: str | None
    captured_at: datetime
    installed: str | None = None


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate key")
        result[key] = value
    return result


# Keys match the stable UNii Manager 3.0.1 catalog. Never guess a family
# from installed version numbers.
FAMILIES = {
    "io": "io_4",
    "ioRev5": "io_5",
    "ioRev6": "io_6",
    "keypad": "keypad_1",
    "keypadRev2": "keypad_2",
    "keypadRev3": "keypad_3",
    "lcdKeypad": "lcdKeypad",
    "knx": "knx",
    "knxRev2": "knxRev2",
    "uwi": "uwi",
    "uwiRev2": "uwiRev2",
    "doorController": "doorController",
    "doorControllerRev2": "doorControllerRev2",
    "busExpander": "busExpander",
    "fogModule": "fogModule",
    "wiegand": "wiegand",
}


def parse_inventory(text: str) -> dict[str, tuple[str, str]]:
    """Parse family=version,version lines into stable positions within a family."""
    if not isinstance(text, str) or len(text) > 4096:
        raise ValueError("Invalid inventory")
    items = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        key, _, values = line.partition("=")
        key = key.strip()
        if key not in FAMILIES:
            raise ValueError("Unknown module family")
        for index, value in enumerate(values.split(","), 1):
            slot = f"{FAMILIES[key]}_{index}"
            if slot in items or not valid_version(value.strip()) or len(items) >= 64:
                raise ValueError("Invalid module data")
            items[slot] = (key, value.strip())
    return items


def compare_catalog(raw: bytes, inventory: str, now: datetime) -> dict[str, Firmware]:
    """Take only the main release for each explicitly configured family."""
    doc = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    if not isinstance(doc, dict):
        raise ValueError("Invalid catalog")
    records = {}
    for slot, (key, installed) in {
        "panel": ("controlPanel", None),
        **parse_inventory(inventory),
    }.items():
        item = doc.get(key)
        latest = item.get("version") if isinstance(item, dict) else None
        if not valid_version(latest):
            if slot == "panel":
                raise ValueError("Invalid control panel release")
            latest = None
        records[slot] = Firmware(latest, now, installed)
    return records
