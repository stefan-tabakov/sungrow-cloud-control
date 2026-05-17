import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.config_entry_oauth2_flow import OAuth2Session

from .api import SungrowApiClient
from .const import DOMAIN, PLATFORMS
from .coordinator import SungrowCloudControlCoordinator
from .device import create_device
from .oauth2_helper import create_oauth2_implementation
from .plant import create_plant

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a single Sungrow plant from a config entry."""
    plant_id = entry.data.get("plant_id", "")
    if not plant_id:
        _LOGGER.error("Config entry has no plant_id")
        return False

    # Create the OAuth2 implementation from stored credentials
    implementation = create_oauth2_implementation(
        hass,
        appkey=entry.data.get("appkey", ""),
        secret_key=entry.data.get("secret_key", ""),
        application_id=entry.data.get("application_id", ""),
        cloud_id=entry.data.get("cloud_id", ""),
        region=entry.data.get("region", "eu"),
        redirect_uri=entry.data.get("redirect_uri", ""),
    )

    session = OAuth2Session(hass, entry, implementation)
    api = SungrowApiClient(
        hass,
        appkey=entry.data.get("appkey", ""),
        secret_key=entry.data.get("secret_key", ""),
        region=entry.data.get("region", "eu"),
        session=session,
    )

    # Fetch detail for this plant
    try:
        detail = await api.get_plant_detail(plant_id)
        plant_data = {"ps_id": plant_id, "ps_name": entry.data.get("plant_name", "")}
        if detail:
            plant_data.update(detail)

        plant = create_plant(plant_data)
        _LOGGER.debug("Created Plant: %s (ID: %s, capacity: %s)",
                       plant.name, plant.id, plant.capacity)
    except Exception as err:
        raise ConfigEntryNotReady(
            f"Failed to fetch plant detail for {plant_id}: {err}"
        ) from err

    # Fetch devices and locate the control device selected during config flow
    device_uuid = entry.data.get("device_uuid", "")
    if not device_uuid:
        _LOGGER.error("Config entry for plant %s has no device_uuid", plant_id)
        return False

    try:
        devices_data = await api.get_plant_devices(plant_id)
        if not devices_data:
            raise ConfigEntryNotReady(
                f"No devices found for plant {plant_id}"
            )

        device_data = next(
            (d for d in devices_data if str(d.get("uuid", "")) == device_uuid),
            None,
        )
        if not device_data:
            _LOGGER.error("Plant %s: control device %s not found", plant_id, device_uuid)
            return False

        device = create_device(device_data)
    except Exception as err:
        raise ConfigEntryNotReady(
            f"Failed to fetch devices for plant {plant_id}: {err}"
        ) from err

    _LOGGER.info("Plant %s: control device %s (%s) uuid=%s type=%s",
                  plant_id, device.name, device.model, device.uuid, device.type)

    # Register the plant as a Home Assistant device
    device_registry = dr.async_get(hass)
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, str(plant.id))},
        name=plant.name,
        manufacturer="Sungrow",
        model="iSolarCloud Plant",
    )

    # Create coordinator and perform initial data load
    coordinator = SungrowCloudControlCoordinator(
        hass, entry, api, plant, device,
    )
    await coordinator.async_config_entry_first_refresh()

    # Store data for this config entry
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {
        "api": api,
        "plant": plant,
        "coordinator": coordinator,
    }

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
        if not hass.data[DOMAIN]:
            hass.data.pop(DOMAIN)

    return unload_ok
