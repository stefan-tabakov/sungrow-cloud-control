import logging
from datetime import datetime
from homeassistant.helpers.config_entry_oauth2_flow import OAuth2Session
from homeassistant.core import HomeAssistant

from .const import (
    SERVERS,
    API_PLANT_LIST,
    API_PLANT_DETAIL,
    API_DEVICE_LIST,
    API_PARAM_SETTING,
    API_PARAM_SETTING_RESULT,
)

_LOGGER = logging.getLogger(__name__)


class SungrowApiException(Exception):
    """Base exception for Sungrow API errors."""
    def __init__(self, message: str, error_code: str = None):
        super().__init__(message)
        self.error_code = error_code


class SungrowAuthenticationError(SungrowApiException):
    """Authentication failed with Sungrow API."""
    pass


class SungrowRateLimitError(SungrowApiException):
    """Rate limit exceeded for Sungrow API."""
    pass


class SungrowApiClient:
    """Client for the Sungrow iSolarCloud V2 API (OAuth2 authentication)."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        appkey: str,
        secret_key: str,
        region: str,
        session: OAuth2Session,
    ):
        self.hass = hass
        self.appkey = appkey
        self._secret_key = secret_key
        self.region = region
        self._session = session

        server = SERVERS.get(self.region, SERVERS["eu"])
        self.base_url = server["gateway"]

    def _get_lang(self) -> str:
        """Map Home Assistant language to Sungrow API lang parameter.
        
        Defaults to English (_en_US) for unsupported languages.
        """
        ha_lang = self.hass.config.language or "en"
        lang_map = {
            "zh": "_zh_CN",
            "en": "_en_US",
            "ja": "_ja_JP",
            "es": "_es_ES",
            "de": "_de_DE",
            "pt": "_pt_BR",
            "fr": "_fr_FR",
            "it": "_it_IT",
            "ko": "_ko_KR",
            "nl": "_nl_NL",
            "pl": "_pl_PL",
            "vi": "_vi_VN",
        }
        # Check for Traditional Chinese first
        if ha_lang in ("zh-Hant", "zh-TW", "zh_TW"):
            return "_zh_TW"
        # Match on primary language code
        primary = ha_lang.split("-")[0].split("_")[0]
        return lang_map.get(primary, "_en_US")

    def _get_headers(self) -> dict:
        """Get common request headers.
        
        The Authorization header is managed by the session (OAuth2Session
        or ConfigFlowOAuth2Session) and is not included here.
        """
        headers = {
            "Content-Type": "application/json",
            "x-access-key": self._secret_key,
        }
        return headers

    def _get_common_body(self) -> dict:
        """Get common body parameters included in every V2 API request."""
        return {
            "appkey": self.appkey,
            "lang": self._get_lang(),
        }

    def _check_api_response(self, res: dict, context: str = "API"):
        """Check iSolarCloud V2 API response for errors.
        
        V2 API uses result_code "1" for success and result_msg "success".
        """
        result_code = res.get("result_code")
        result_msg = res.get("result_msg", "")

        # Success: result_code "1" means success in Sungrow V2 API
        if result_code is not None and str(result_code) == "1":
            return

        # No result_code means raw/unexpected response — treat as success
        if result_code is None:
            return

        # Error case
        result_code_str = str(result_code)
        error_msg = f"{context} error - Code: {result_code_str}, Message: {result_msg}"
        _LOGGER.error(error_msg)

        # Authentication / token errors
        if "token" in result_msg.lower() or "unauthorized" in result_msg.lower():
            raise SungrowAuthenticationError(error_msg, result_code_str)

        # Rate limit errors
        if "frequency" in result_msg.lower() or "rate" in result_msg.lower():
            raise SungrowRateLimitError(error_msg, result_code_str)

        raise SungrowApiException(error_msg, result_code_str)

    async def _api_request(self, endpoint: str, payload: dict = None, context: str = "API") -> dict:
        """Make an authenticated V2 API request via the session."""
        url = f"{self.base_url}{endpoint}"

        # Merge common body params with endpoint-specific payload
        body = self._get_common_body()
        if payload:
            body.update(payload)

        headers = self._get_headers()

        _LOGGER.debug("API request to %s", url)
        _LOGGER.debug("Request payload: %s", body)
        _LOGGER.debug("Access token: %s", self._session.token["access_token"])

        try:
            resp = await self._session.async_request(
                "POST", url, json=body, headers=headers,
            )

            if resp.status != 200:
                error_text = await resp.text()
                _LOGGER.error("%s API error (status %d): %s", context, resp.status, error_text)
                raise SungrowApiException(f"{context} failed with HTTP {resp.status}")

            res = await resp.json()
            _LOGGER.debug("%s API response: %s", context, res)

            self._check_api_response(res, context)
            return res

        except SungrowAuthenticationError:
            raise
        except SungrowApiException:
            raise
        except Exception as err:
            _LOGGER.error("Unexpected error in %s request: %s", context, err)
            raise SungrowApiException(f"{context} unexpected error: {err}") from err

    # ──────────────────────────────────────────────────────────
    # Monitoring endpoints
    # ──────────────────────────────────────────────────────────

    async def _paginated_request(
        self, endpoint: str, payload: dict, context: str, page_size: int = 100,
    ) -> list:
        """Fetch all pages from a paginated API endpoint.

        Iterates pages until fewer than page_size items are returned.
        """
        all_items: list = []
        page = 1

        while True:
            paged_payload = {**payload, "page": page, "size": page_size}
            res = await self._api_request(endpoint, payload=paged_payload, context=context)

            data = res.get("result_data", {})
            if isinstance(data, dict):
                items = data.get("pageList", data.get("list", []))
            elif isinstance(data, list):
                items = data
            else:
                items = []

            all_items.extend(items)

            if len(items) < page_size:
                break
            page += 1

        return all_items

    async def get_plants(self) -> list:
        """Get all plants/power stations from iSolarCloud V2 API."""
        _LOGGER.info("Getting plants from iSolarCloud V2 API")
        plants = await self._paginated_request(API_PLANT_LIST, {}, "GetPlants")
        _LOGGER.debug("Found %d plants", len(plants))
        return plants

    async def get_plant_detail(self, ps_id: str) -> dict:
        """Get detailed information for a specific plant."""
        res = await self._api_request(
            API_PLANT_DETAIL,
            payload={"ps_ids": ps_id},
            context="GetPlantDetail",
        )

        data = res.get("result_data", {})
        _LOGGER.debug("GetPlantDetail raw result_data type=%s: %s", type(data).__name__, data)

        if isinstance(data, dict):
            # May contain pageList or data_list with the actual plant info
            page_list = data.get("pageList", data.get("data_list"))
            if isinstance(page_list, list) and page_list:
                return page_list[0]
            return data
        elif isinstance(data, list) and data:
            return data[0]
        return {}

    async def get_plant_devices(self, ps_id: str) -> list:
        """Get list of devices for a plant."""
        return await self._paginated_request(
            API_DEVICE_LIST, {"ps_id": ps_id}, "GetDeviceList",
        )

    # ──────────────────────────────────────────────────────────
    # Parameter Setting (async dispatch + poll)
    # ──────────────────────────────────────────────────────────

    async def param_setting(
        self, set_type: int, uuid: str, param_list: list[dict],
        task_name: str = None, expire_second: int = 300,
    ) -> dict:
        """Dispatch a parameter task.
        
        POST /openapi/platform/paramSetting
        set_type: 0=Write, 2=Readback
        Returns raw result_data dict from the API.
        """
        if not task_name:
            task_name = f"{datetime.now().strftime('%Y-%m-%d %H:%M')} HA control"

        res = await self._api_request(
            API_PARAM_SETTING,
            payload={
                "set_type": set_type,
                "uuid": uuid,
                "task_name": task_name,
                "expire_second": expire_second,
                "param_list": param_list,
            },
            context="ParamSetting",
        )
        return res.get("result_data", {})

    async def get_param_setting_task(self, task_id: str, uuid: str) -> dict:
        """Get the status/result of a previously dispatched parameter task.
        
        POST /openapi/platform/getParamSettingTask
        Returns raw result_data dict from the API.
        """
        res = await self._api_request(
            API_PARAM_SETTING_RESULT,
            payload={"task_id": task_id, "uuid": uuid},
            context="GetParamSettingTask",
        )
        return res.get("result_data", {})

