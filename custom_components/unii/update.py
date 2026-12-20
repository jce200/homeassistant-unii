"""Read-only UNii firmware updates."""

from homeassistant.components.update import UpdateDeviceClass, UpdateEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .firmware_entity import FirmwareEntity, async_setup_firmware


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Use the same catalog as the firmware status sensors."""
    await async_setup_firmware(hass, entry, async_add_entities, UNiiFirmwareUpdate)


class UNiiFirmwareUpdate(FirmwareEntity, UpdateEntity):
    """Report newer releases only. No installation action."""

    _attr_device_class = UpdateDeviceClass.FIRMWARE
