"""Read-only UNii firmware comparisons using UNii Manager metadata."""

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util

from . import UNiiCoordinator
from .catalog import async_catalog
from .const import CONF_FIRMWARE_ONLINE, CONF_MODULE_VERSIONS
from .firmware import MAX_AGE, Firmware, valid_version

_LOGGER = logging.getLogger(__name__)


async def async_setup_firmware(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    entity_type: type["FirmwareEntity"],
) -> None:
    """Share one optional catalog check between both entity platforms."""

    def options() -> tuple[bool, str]:
        return (
            entry.options.get(CONF_FIRMWARE_ONLINE, False),
            entry.options.get(CONF_MODULE_VERSIONS, ""),
        )

    async def read() -> dict[str, Firmware]:
        online, inventory = options()
        if not online:
            coordinator.update_interval = None
            return {}
        try:
            result = await async_catalog(hass, inventory)
        except UpdateFailed:
            coordinator.update_interval = timedelta(hours=1)
            raise
        coordinator.update_interval = timedelta(days=1)
        return result

    panel = entry.runtime_data
    coordinator = getattr(panel, "firmware_coordinator", None)
    first_platform = coordinator is None
    if first_platform:
        panel.firmware_coordinator = coordinator = DataUpdateCoordinator(
            hass,
            _LOGGER,
            name=f"UNii firmware {entry.entry_id}",
            config_entry=entry,
            update_interval=None,
            update_method=read,
        )
    known: set[str] = set()

    @callback
    def discover() -> None:
        slots = list(coordinator.data or {}) if coordinator.last_update_success else []
        if options()[0] and "panel" not in slots:
            slots.insert(0, "panel")
        added = [slot for slot in slots if slot not in known]
        if added:
            async_add_entities(
                [entity_type(coordinator, panel, slot) for slot in added]
            )
            known.update(added)

    entry.async_on_unload(coordinator.async_add_listener(discover))
    discover()
    if not first_platform:
        return

    previous = options()

    async def changed(_hass: HomeAssistant, _entry: ConfigEntry) -> None:
        nonlocal previous
        if options() != previous:
            previous = options()
            await coordinator.async_refresh()

    entry.async_on_unload(entry.add_update_listener(changed))
    if previous[0]:
        entry.async_create_background_task(
            hass, coordinator.async_refresh(), "UNii firmware check"
        )


class FirmwareEntity(CoordinatorEntity):
    """Common version data for update entities and comparison sensors."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: DataUpdateCoordinator, panel: UNiiCoordinator, slot: str
    ):
        super().__init__(coordinator)
        self.panel = panel
        self.slot = slot
        self._attr_device_info = panel.device_info
        self._attr_unique_id = f"{panel.config_entry_id}_firmware_{slot}"
        self._attr_translation_key = "panel"
        if slot != "panel" and slot.count("_") == 1:
            family, number = slot.split("_")
            self._attr_translation_key = "module"
            self._attr_translation_placeholders = {"family": family, "number": number}
        elif slot != "panel":
            kind, revision, number = slot.split("_")
            self._attr_translation_key = kind
            self._attr_translation_placeholders = {
                "revision": revision,
                "number": number,
            }

    @property
    def record(self) -> Firmware | None:
        return (self.coordinator.data or {}).get(self.slot)

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.panel.unii.connected
            and self.record is not None
            and dt_util.utcnow() - self.record.captured_at < MAX_AGE
            and self.installed_version is not None
            and self.latest_version is not None
        )

    @property
    def installed_version(self) -> str | None:
        if self.slot == "panel":
            info = self.panel.unii.equipment_information
            version = str(getattr(info, "software_version", None))
            return version if valid_version(version) else None
        return self.record.installed if self.record else None

    @property
    def latest_version(self) -> str | None:
        return self.record.latest if self.record else None

    @property
    def firmware_status(self) -> str | None:
        """Compare numeric version components, independently of HA's skip flag."""
        if not self.available:
            return None
        installed = tuple(map(int, self.installed_version.split(".")))
        latest = tuple(map(int, self.latest_version.split(".")))
        if installed > latest:
            return "installed_newer"
        if installed < latest:
            return "update_available"
        return "current"

    @property
    def extra_state_attributes(self) -> dict:
        if not self.record:
            return {}
        return {
            "firmware_status": self.firmware_status,
            "source": "UNii Manager online",
            "captured_at": self.record.captured_at.isoformat(),
            "installed_source": ("panel" if self.slot == "panel" else "manual"),
        }

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self.panel.async_add_listener(self._handle_coordinator_update)
        )
