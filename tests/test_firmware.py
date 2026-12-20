"""Checks for read-only access to the UNii Manager release catalog."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.unii import catalog, update
from custom_components.unii.firmware import compare_catalog, parse_inventory

NOW = datetime.now(timezone.utc)
RAW = json.dumps(
    {
        "controlPanel": {
            "version": "2.22.2",
            "fileName": "ignored.hex",
            "otherVersions": [{"version": "9.9.9"}],
        },
        "io": {"version": "2.3.0"},
        "keypad": {"version": "2.8.5"},
        "lcdKeypad": {"version": "2.11.1"},
    }
).encode()


def test_main_version_only():
    data = compare_catalog(
        RAW, "io=2.3.0,2.2.9\nkeypad=2.11.0\nlcdKeypad=2.11.0\nioRev6=1.0.0", NOW
    )
    assert data["panel"].latest == "2.22.2"
    assert data["io_4_2"].installed == "2.2.9"
    assert data["keypad_1_1"].latest == "2.8.5"
    assert data["lcdKeypad_1"].latest == "2.11.1"
    assert data["io_6_1"].latest is None


@pytest.mark.parametrize(
    "text",
    [
        "io=2.3.0\nio=2.3.1",
        "keypad=2.8",
        "io=0.0.0",
        "unknown=1.2.3",
        "controlPanel=2.2.2",
        "io=2.3.0,",
        "io=" + ",".join(["2.3.0"] * 65),
    ],
)
def test_bad_inventory(text):
    with pytest.raises(ValueError):
        parse_inventory(text)


class Reply:
    def __init__(self, body, status=200):
        self.body = body
        self.status = status
        self.content = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def iter_chunked(self, n):
        for i in range(0, len(self.body), n):
            yield self.body[i : i + n]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        Reply(b"{}", 403),
        Reply(b"{}", 302),
        Reply(b"bad"),
        Reply(b"["),
        Reply(b"x" * (catalog.LIMIT + 1)),
        Reply(b'{"controlPanel":{"version":"1.0.0-beta"}}'),
    ],
)
async def test_failure(reply):
    session = Mock()
    session.get.return_value = reply
    with patch.object(catalog, "async_get_clientsession", return_value=session):
        with pytest.raises(UpdateFailed):
            await catalog.async_catalog(None, "")
    session.get.assert_called_once_with(catalog.CATALOG_URL, allow_redirects=False)


@pytest.mark.asyncio
async def test_daily(tmp_path):
    hass = HomeAssistant(str(tmp_path))
    panel = SimpleNamespace(
        config_entry_id="site1",
        device_info={},
        unii=SimpleNamespace(
            connected=True,
            equipment_information=SimpleNamespace(software_version="2.22.2"),
        ),
    )
    tasks = []
    entry = SimpleNamespace(
        entry_id="site1",
        runtime_data=panel,
        pref_disable_polling=False,
        options={
            "firmware_online": True,
            "module_versions": "keypad=2.11.0\nlcdKeypad=2.11.0",
        },
        async_on_unload=Mock(),
        add_update_listener=Mock(),
        async_create_background_task=lambda hass, coro, name: tasks.append(
            asyncio.create_task(coro)
        ),
    )
    entities = []
    client = Mock()
    client.get.side_effect = [Reply(RAW), Reply(b"", 503), Reply(RAW)]
    with patch.object(catalog, "async_get_clientsession", return_value=client):
        await update.async_setup_entry(hass, entry, entities.extend)
        await asyncio.gather(*tasks)
        central, keypad, lcd = entities
        coord = central.coordinator
        try:
            assert coord.update_interval == timedelta(days=1)
            assert all(e.available for e in entities)
            assert central.state == keypad.state == "off"
            assert (
                lcd.state == "on"
                and lcd.extra_state_attributes["installed_source"] == "manual"
            )
            await coord.async_refresh()
            assert coord.update_interval == timedelta(hours=1)
            assert all(not e.available for e in entities)
            await coord.async_refresh()
            assert coord.update_interval == timedelta(days=1)
            assert central.available
            entry.options = {}
            await entry.add_update_listener.call_args.args[0](hass, entry)
            assert coord.update_interval is None
            assert all(not e.available for e in entities)
            assert client.get.call_count == 3
        finally:
            await coord.async_shutdown()


def test_all_supported_families():
    from custom_components.unii.firmware import FAMILIES

    inventory = "\n".join(f"{key}=1.0.0" for key in FAMILIES)
    raw = json.dumps(
        {key: {"version": "1.0.1"} for key in ["controlPanel", *FAMILIES]}
    ).encode()
    records = compare_catalog(raw, inventory, NOW)
    assert len(records) == 17
    assert all(record.latest == "1.0.1" for record in records.values())


@pytest.mark.asyncio
async def test_options_flow():
    from custom_components.unii.config_flow import UNiiOptionsFlowHandler

    flow = UNiiOptionsFlowHandler()
    result = await flow.async_step_init(
        {"firmware_online": True, "module_versions": "badkey=1.0.0"}
    )
    assert result["errors"] == {"module_versions": "invalid_firmware_inventory"}
    valid = {"firmware_online": True, "module_versions": "io=2.3.0\nkeypad=2.8.5"}
    assert (await flow.async_step_init(valid))["data"] == valid


@pytest.mark.parametrize(
    ("installed", "latest", "expected", "update_state"),
    [
        ("2.8.5", "2.8.5", "current", "off"),
        ("2.8.5", "2.11.0", "update_available", "on"),
        ("2.11.0", "2.8.5", "installed_newer", "off"),
        ("2.22.9", "2.22.10", "update_available", "on"),
    ],
)
def test_status(installed, latest, expected, update_state):
    from custom_components.unii.firmware import Firmware
    from custom_components.unii.sensor import UNiiFirmwareStatus

    slot = "keypad_1_1"
    panel = SimpleNamespace(
        config_entry_id="site", device_info={}, unii=SimpleNamespace(connected=True)
    )
    coord = SimpleNamespace(
        data={slot: Firmware(latest, NOW, installed)}, last_update_success=True
    )
    sensor = UNiiFirmwareStatus(coord, panel, slot)
    entity = update.UNiiFirmwareUpdate(coord, panel, slot)
    assert (
        sensor.native_value
        == entity.extra_state_attributes["firmware_status"]
        == expected
    )
    assert entity.state == update_state
    assert sensor.extra_state_attributes["installed_version"] == installed
    assert sensor.extra_state_attributes["latest_version"] == latest
    coord.last_update_success = False
    assert not sensor.available and sensor.native_value is None


@pytest.mark.asyncio
async def test_default_no_network_or_entities(tmp_path):
    hass = HomeAssistant(str(tmp_path))
    entry = SimpleNamespace(
        entry_id="test",
        runtime_data=SimpleNamespace(),
        options={},
        async_on_unload=Mock(),
        add_update_listener=Mock(),
        async_create_background_task=Mock(),
        pref_disable_polling=False,
    )
    entities = []
    with patch.object(catalog, "async_get_clientsession") as session:
        await update.async_setup_entry(hass, entry, entities.extend)
        coordinator = entry.runtime_data.firmware_coordinator
        try:
            assert coordinator.update_interval is None
            await coordinator.async_refresh()
            assert entities == []
            session.assert_not_called()
            entry.async_create_background_task.assert_not_called()
        finally:
            await coordinator.async_shutdown()
