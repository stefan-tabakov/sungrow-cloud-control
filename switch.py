from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.config_entries import ConfigEntry

from .const import DOMAIN, SWITCH_PARAMS, SwitchParamConfig
from .coordinator import SungrowCloudControlCoordinator
from .entity import SungrowBaseEntity
from .plant import Plant

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Sungrow switches from a config entry."""
    data = hass.data[DOMAIN][config_entry.entry_id]
    coordinator = data["coordinator"]
    plant = data["plant"]

    entities = [
        ParamSwitch(coordinator, plant, key, cfg)
        for key, cfg in SWITCH_PARAMS.items()
    ]

    async_add_entities(entities)


class ParamSwitch(SungrowBaseEntity, SwitchEntity):
    """Generic switch entity driven by SWITCH_PARAMS registry."""

    def __init__(
        self, coordinator: SungrowCloudControlCoordinator, plant: Plant,
        key: str, cfg: SwitchParamConfig,
    ) -> None:
        """Initialize the switch."""
        super().__init__(coordinator, plant)
        self._key = key
        self._cfg = cfg
        self._param_code = cfg.param_code
        self._attr_name = f"{plant.name} {cfg.name_suffix}"
        self._attr_unique_id = f"{plant.id}_{key}"

    def _resolve_value(self, values: dict) -> str:
        """Resolve the API value for the current device type."""
        return values.get(self.coordinator.device.type, values["default"])

    @property
    def is_on(self) -> bool | None:
        """Return true if the parameter is in the 'on' state."""
        if not self.coordinator.data:
            return None
        config_params = self.coordinator.data.get("config_params", {})
        raw = config_params.get(self._param_code)
        if raw is None:
            return None
        on_val = self._resolve_value(self._cfg.on_values)
        return str(raw) == on_val

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        if not (super().available and self.coordinator.data):
            return False
        return self.coordinator.data.get("data_available", False)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on."""
        _LOGGER.debug("Switch ON %s for plant %s", self._key, self._plant.name)
        success = await self.coordinator.async_set_switch(self._key, turn_on=True)
        if success:
            self.async_write_ha_state()
        else:
            _LOGGER.warning("Failed to turn on %s for plant %s", self._key, self._plant.name)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off."""
        _LOGGER.debug("Switch OFF %s for plant %s", self._key, self._plant.name)
        success = await self.coordinator.async_set_switch(self._key, turn_on=False)
        if success:
            self.async_write_ha_state()
        else:
            _LOGGER.warning("Failed to turn off %s for plant %s", self._key, self._plant.name)
