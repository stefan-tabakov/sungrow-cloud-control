import asyncio
import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import SungrowApiClient, SungrowRateLimitError, SungrowApiException
from .const import READBACK_PARAM_CODES, SWITCH_PARAMS, NUMBER_PARAMS
from .device import Device
from .plant import Plant

_LOGGER = logging.getLogger(__name__)

_UPDATE_INTERVAL = timedelta(seconds=300)
_REFRESH_COOLDOWN_SECONDS = 10

# Polling constants for task completion
_POLL_MAX_ATTEMPTS = 10
_POLL_INITIAL_INTERVAL = 5.0
_POLL_MAX_INTERVAL = 60.0


class SungrowCloudControlData(dict):
    """Coordinator data for a single plant."""
    pass


class SungrowCloudControlCoordinator(DataUpdateCoordinator[SungrowCloudControlData]):
    """Manages fetching data from the Sungrow iSolarCloud API for a single plant."""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        api_client: SungrowApiClient,
        plant: Plant,
        device: Device,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"Sungrow {plant.name}",
            config_entry=config_entry,
            update_interval=_UPDATE_INTERVAL,
            request_refresh_debouncer=Debouncer(
                hass,
                _LOGGER,
                cooldown=_REFRESH_COOLDOWN_SECONDS,
                immediate=False,
            ),
        )
        self.api_client = api_client
        self.plant = plant
        self.device = device
        self._poll_task_handle: asyncio.Task | None = None

    # ──────────────────────────────────────────────────────────
    # Task dispatch and polling
    # ──────────────────────────────────────────────────────────

    def _extract_task_id(self, result_data: dict) -> str | None:
        """Extract task_id from a paramSetting API response.
        
        Returns task_id on success, None if the dispatch was rejected.
        Logs details about failures including per-device codes.
        """
        check_result = result_data.get("check_result", "")
        dev_result_list = result_data.get("dev_result_list", [])

        if check_result != "1":
            msg = dev_result_list[0].get("msg", "Unknown") if dev_result_list else "Unknown"
            _LOGGER.warning(
                "Plant %s: dispatch rejected (check_result=%s): %s",
                self.plant.id, check_result, msg,
            )
            return None

        for dev in dev_result_list:
            code = dev.get("code")
            dev_uuid = str(dev.get("uuid", ""))
            if code == "1" and dev.get("task_id") and dev_uuid == self.device.uuid:
                return str(dev["task_id"])
            elif code != "1":
                _LOGGER.warning(
                    "Plant %s: device %s dispatch code=%s msg=%s",
                    self.plant.id, dev_uuid, code, dev.get("msg", "Unknown"),
                )

        _LOGGER.warning("Plant %s: dispatch returned no task_id", self.plant.id)
        return None

    async def _poll_task(
        self, task_id: str,
        max_attempts: int = _POLL_MAX_ATTEMPTS,
        initial_interval: float = _POLL_INITIAL_INTERVAL,
        max_interval: float = _POLL_MAX_INTERVAL,
    ) -> dict | None:
        """Poll getParamSettingTask until the task completes or times out.
        
        command_status: 2=In Progress, 8=Completed
        Uses exponential backoff: 5s, 10s, 20s, 40s, 60s, 60s, ...
        Returns result_data on completion, None on failure/timeout.
        """
        interval = initial_interval
        for attempt in range(1, max_attempts + 1):
            await asyncio.sleep(interval)

            data = await self.api_client.get_param_setting_task(task_id, self.device.uuid)
            status = int(data.get("command_status", 0))
            _LOGGER.debug(
                "Plant %s: task %s poll %d/%d status=%s",
                self.plant.id, task_id, attempt, max_attempts, status,
            )

            if status == 8:  # Completed
                return data
            if status != 2:  # Not in progress and not completed
                _LOGGER.warning(
                    "Plant %s: task %s unexpected status=%s", self.plant.id, task_id, status,
                )
                return None

            interval = min(interval * 2, max_interval)

        _LOGGER.warning(
            "Plant %s: task %s timed out after %d attempts", self.plant.id, task_id, max_attempts,
        )
        return None

    def _extract_params(self, result_data: dict) -> dict[int, str]:
        """Extract parameter values from a completed readback task.
        
        Returns dict keyed by param_code (int) with display-ready string values.
        Applies read_scale for number params so entities can use values directly.
        Only includes params with command_status=4 (success).
        """
        # Build param_code → read_scale lookup from number param configs
        read_scales = {
            cfg.param_code: cfg.read_scale
            for cfg in NUMBER_PARAMS.values()
            if cfg.read_scale != 1
        }

        params = {}
        for param in result_data.get("param_list", []):
            param_code = param.get("param_code")
            return_value = param.get("return_value")
            cmd_status = int(param.get("command_status", 0))
            if cmd_status == 4 and param_code and return_value not in (None, ""):
                code = int(param_code)
                value = return_value
                if code in read_scales:
                    value = str(float(value) / read_scales[code])
                params[code] = value
                _LOGGER.debug("Readback param %s = %s", param_code, value)
        return params

    async def _read_params(self) -> dict[int, str]:
        """Dispatch a readback task, poll for completion, extract param values.
        
        Returns dict of {param_code: value}. Empty dict on failure.
        """
        result_data = await self.api_client.param_setting(
            set_type=2,
            uuid=self.device.uuid,
            param_list=[{"param_code": code} for code in READBACK_PARAM_CODES],
        )

        task_id = self._extract_task_id(result_data)
        if not task_id:
            return {}

        result = await self._poll_task(task_id)
        if not result:
            return {}

        return self._extract_params(result)

    # ──────────────────────────────────────────────────────────
    # DataUpdateCoordinator interface
    # ──────────────────────────────────────────────────────────

    async def _async_update_data(self) -> SungrowCloudControlData:
        """Fetch parameter readback from the API."""
        try:
            config_params = await self._read_params()
            _LOGGER.debug("Plant %s: config_params=%s", self.plant.id, config_params)

            return SungrowCloudControlData(
                config_params=config_params,
                data_available=bool(config_params),
            )

        except SungrowRateLimitError as err:
            raise UpdateFailed(
                f"Plant {self.plant.id} rate limit (code {err.error_code})"
            ) from err
        except SungrowApiException as err:
            raise UpdateFailed(
                f"Plant {self.plant.id} API error (code {err.error_code}): {err}"
            ) from err

    # ──────────────────────────────────────────────────────────
    # Entity write methods
    # ──────────────────────────────────────────────────────────

    def _resolve_value(self, values: dict[int | str, str]) -> str:
        """Resolve the API value for the current device type."""
        return values.get(self.device.type, values["default"])

    def _optimistic_update(self, updates: dict[int, str]) -> None:
        """Optimistically update config_params with display-ready values."""
        if self.data is not None:
            new_data = SungrowCloudControlData(self.data)
            params = new_data.setdefault("config_params", {})
            params.update(updates)
            self.async_set_updated_data(new_data)

    async def async_set_switch(self, switch_key: str, turn_on: bool) -> bool:
        """Set a switch, combining linked number param as needed.

        ON: send switch on_value + linked number at 0%.
        OFF: send switch off_value only.
        """
        sw_cfg = SWITCH_PARAMS[switch_key]

        if turn_on:
            on_val = self._resolve_value(sw_cfg.on_values)
            optimistic = {sw_cfg.param_code: on_val}
            api_params = [{"param_code": sw_cfg.param_code, "set_value": on_val}]
            if sw_cfg.linked_number and sw_cfg.linked_number in NUMBER_PARAMS:
                num_cfg = NUMBER_PARAMS[sw_cfg.linked_number]
                optimistic[num_cfg.param_code] = "0"
                api_params.append({"param_code": num_cfg.param_code, "set_value": "0"})
        else:
            off_val = self._resolve_value(sw_cfg.off_values)
            optimistic = {sw_cfg.param_code: off_val}
            api_params = [{"param_code": sw_cfg.param_code, "set_value": off_val}]

        self._optimistic_update(optimistic)
        return await self._async_set_params(api_params)

    async def async_set_number(self, number_key: str, value: float) -> bool:
        """Set a number, combining linked switch param as needed.

        Below disable_threshold: send linked switch ON + number value.
        At or above disable_threshold: send linked switch OFF.
        """
        num_cfg = NUMBER_PARAMS[number_key]
        api_value = str(int(value * num_cfg.write_scale))
        optimistic = {num_cfg.param_code: str(value)}
        api_params = [{"param_code": num_cfg.param_code, "set_value": api_value}]

        # Include linked switch: OFF above disable_threshold, ON below
        if num_cfg.linked_switch and num_cfg.linked_switch in SWITCH_PARAMS:
            sw_cfg = SWITCH_PARAMS[num_cfg.linked_switch]
            if value >= num_cfg.disable_threshold:
                sw_val = self._resolve_value(sw_cfg.off_values)
            else:
                sw_val = self._resolve_value(sw_cfg.on_values)
            optimistic[sw_cfg.param_code] = sw_val
            api_params.append({"param_code": sw_cfg.param_code, "set_value": sw_val})

        self._optimistic_update(optimistic)
        return await self._async_set_params(api_params)

    # ──────────────────────────────────────────────────────────
    # Low-level param dispatch
    # ──────────────────────────────────────────────────────────

    async def _async_set_params(self, param_list: list[dict]) -> bool:
        """Dispatch a write command to the API.

        Callers are responsible for optimistic updates before calling this.
        Returns True if accepted, False if rejected.
        Polling for completion and data refresh happen in a background task.
        """
        _LOGGER.debug("Plant %s setting params: %s", self.plant.id, param_list)

        # Dispatch write — check if the API accepted the command
        try:
            result_data = await self.api_client.param_setting(
                set_type=0, uuid=self.device.uuid, param_list=param_list,
            )
        except Exception as err:
            _LOGGER.error("Plant %s write dispatch error: %s", self.plant.id, err)
            await self.async_request_refresh()
            return False

        task_id = self._extract_task_id(result_data)
        if not task_id:
            await self.async_request_refresh()
            return False

        # Cancel any previous poll task before starting a new one
        if self._poll_task_handle is not None and not self._poll_task_handle.done():
            self._poll_task_handle.cancel()
            _LOGGER.debug("Plant %s: cancelled previous poll task", self.plant.id)

        # Poll for completion + refresh in background (auto-cancelled on unload)
        self._poll_task_handle = self.config_entry.async_create_background_task(
            self.hass,
            self._poll_and_refresh(task_id),
            name=f"sungrow_poll_{self.plant.id}_{task_id}",
        )
        return True

    async def _poll_and_refresh(self, task_id: str) -> None:
        """Background: poll write task completion, then refresh coordinator data."""
        try:
            result = await self._poll_task(task_id)
            if result:
                _LOGGER.debug("Plant %s write task %s completed", self.plant.id, task_id)
            else:
                _LOGGER.warning("Plant %s write task %s failed/timed out", self.plant.id, task_id)
        except asyncio.CancelledError:
            _LOGGER.debug("Plant %s poll task %s cancelled", self.plant.id, task_id)
            raise
        except Exception as err:
            _LOGGER.error("Plant %s poll error: %s", self.plant.id, err)

        # Re-read actual values from API to reconcile optimistic state
        await self.async_request_refresh()
