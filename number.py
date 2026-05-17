from __future__ import annotations

import logging

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.config_entries import ConfigEntry

from .const import DOMAIN, NUMBER_PARAMS, NumberParamConfig
from .coordinator import SungrowCloudControlCoordinator
from .entity import SungrowBaseEntity
from .plant import Plant

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Sungrow numbers from a config entry."""
    data = hass.data[DOMAIN][config_entry.entry_id]
    coordinator = data["coordinator"]
    plant = data["plant"]

    entities = [
        ParamNumber(coordinator, plant, key, cfg)
        for key, cfg in NUMBER_PARAMS.items()
    ]

    async_add_entities(entities)


class ParamNumber(SungrowBaseEntity, NumberEntity):
    """Generic number entity driven by NUMBER_PARAMS registry."""

    def __init__(
        self, coordinator: SungrowCloudControlCoordinator, plant: Plant,
        key: str, cfg: NumberParamConfig,
    ) -> None:
        """Initialize the number."""
        super().__init__(coordinator, plant)
        self._key = key
        self._cfg = cfg
        self._param_code = cfg.param_code
        self._attr_name = f"{plant.name} {cfg.name_suffix}"
        self._attr_unique_id = f"{plant.id}_{key}"
        self._attr_native_min_value = cfg.min
        self._attr_native_max_value = cfg.max
        self._attr_native_step = cfg.step
        self._attr_native_unit_of_measurement = cfg.unit
        self._attr_mode = NumberMode.BOX

    @property
    def native_value(self) -> float | None:
        """Return current display value from coordinator data."""
        if not self.coordinator.data:
            return None
        config_params = self.coordinator.data.get("config_params", {})
        raw = config_params.get(self._param_code)
        if raw is None:
            return None
        try:
            return round(float(raw), 1)
        except (ValueError, TypeError):
            return None

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        if not (super().available and self.coordinator.data):
            return False
        return self.coordinator.data.get("data_available", False)

    async def async_set_native_value(self, value: float) -> None:
        """Set the value."""
        _LOGGER.debug("Setting %s for plant %s to %s", self._key, self._plant.name, value)
        success = await self.coordinator.async_set_number(self._key, value)
        if success:
            self.async_write_ha_state()
        else:
            _LOGGER.warning("Failed to set %s for plant %s", self._key, self._plant.name)
