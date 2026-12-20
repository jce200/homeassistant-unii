"""Read only release metadata from the production UNii Manager catalog."""

import asyncio

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from .firmware import Firmware, compare_catalog

CATALOG_URL = "https://uniifirmwarestprod.blob.core.windows.net/unii/latest.json"
LIMIT = 256 * 1024


async def async_catalog(hass: HomeAssistant, inventory: str) -> dict[str, Firmware]:
    """Never send panel data, request binaries, follow redirects or use credentials."""
    session = async_get_clientsession(hass)
    try:
        async with asyncio.timeout(12):
            async with session.get(CATALOG_URL, allow_redirects=False) as response:
                if response.status != 200:
                    raise UpdateFailed(f"UNii firmware catalog HTTP {response.status}")
                raw = bytearray()
                async for chunk in response.content.iter_chunked(8192):
                    raw.extend(chunk)
                    if len(raw) > LIMIT:
                        raise UpdateFailed("UNii firmware catalog too large")
        return compare_catalog(bytes(raw), inventory, dt_util.utcnow())
    except (TimeoutError, aiohttp.ClientError) as exc:
        raise UpdateFailed("Cannot reach UNii firmware catalog") from exc
    except (ValueError, RecursionError, OverflowError) as exc:
        raise UpdateFailed("Invalid UNii firmware metadata") from exc
