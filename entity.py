from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SungrowCloudControlCoordinator
from .plant import Plant


class SungrowBaseEntity(CoordinatorEntity[SungrowCloudControlCoordinator]):
    """Base class for Sungrow entities."""

    def __init__(self, coordinator: SungrowCloudControlCoordinator, plant: Plant) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._plant = plant

    @property
    def device_info(self) -> DeviceInfo:
        """Return the device info."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._plant.id)},
            name=self._plant.name,
            manufacturer="Sungrow",
            model="iSolarCloud Plant",
        )
