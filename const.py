from dataclasses import dataclass

DOMAIN = "sungrow_cloud_control"

# Platforms
SWITCH = "switch"
NUMBER = "number"
PLATFORMS = [SWITCH, NUMBER]

# Entity keys
PLANT_FEED_IN_LIMIT_SWITCH = "plant_feed_in_limit_switch"
PLANT_FEED_IN_LIMIT_NUMBER = "plant_feed_in_limit_number"

# iSolarCloud V2 API regional servers
# Each region has a web portal (authorize) and API gateway
SERVERS = {
    "eu": {
        "name": "Europe",
        "gateway": "https://gateway.isolarcloud.eu",
        "web": "https://web3.isolarcloud.eu",
    },
    "global": {
        "name": "Global",
        "gateway": "https://gateway.isolarcloud.com",
        "web": "https://web3.isolarcloud.com",
    },
    "au": {
        "name": "Australia",
        "gateway": "https://augateway.isolarcloud.com",
        "web": "https://web3.isolarcloud.com",
    },
    "cn": {
        "name": "China",
        "gateway": "https://gateway.isolarcloud.com.cn",
        "web": "https://web3.isolarcloud.com.cn",
    },
}

DEFAULT_REGION = "eu"

# OAuth2 endpoints (appended to gateway URL)
TOKEN_PATH = "/openapi/apiManage/token"
REFRESH_TOKEN_PATH = "/openapi/apiManage/refreshToken"

# Authorize URL pattern: {web}/#/authorized-app?cloudId={cloud_id}&applicationId={app_id}&redirectUrl={redirect_uri}
AUTHORIZE_PATH = "/#/authorized-app"

# V2 API endpoint paths (appended to gateway URL)
API_PLANT_LIST = "/openapi/platform/queryPowerStationList"
API_PLANT_DETAIL = "/openapi/platform/getPowerStationDetail"
API_DEVICE_LIST = "/openapi/platform/getDeviceListByPsId"
API_PARAM_SETTING = "/openapi/platform/paramSetting"
API_PARAM_SETTING_RESULT = "/openapi/platform/getParamSettingTask"

# Control parameter codes (Appendix 10)
PARAM_FEED_IN_LIMITATION = 10012              # Enable/Disable feed-in limitation
PARAM_FEED_IN_LIMITATION_RATIO = 10014        # 0-1000 = 0%-100%

# ──────────────────────────────────────────────────────────
# Parameter control registry
# ──────────────────────────────────────────────────────────

@dataclass(frozen=True)
class SwitchParamConfig:
    """Configuration for a switch entity tied to a parameter code.
    
    on_values / off_values: device_type (int) → API value, with "default" fallback.
    linked_number: key into NUMBER_PARAMS for the ratio control paired with this switch.
    """
    name_suffix: str
    param_code: int
    on_values: dict[int | str, str]
    off_values: dict[int | str, str]
    linked_number: str | None = None


@dataclass(frozen=True)
class NumberParamConfig:
    """Configuration for a number entity tied to a parameter code.
    
    write_scale: API set_value = display value * write_scale (e.g. 50.0% → 500).
    read_scale: display value = API return_value / read_scale.
    linked_switch: key into SWITCH_PARAMS for the switch paired with this number.
    disable_threshold: value at or above which the linked switch is turned OFF.
    """
    name_suffix: str
    param_code: int
    min: float = 0
    max: float = 100
    step: float = 1
    unit: str | None = None
    write_scale: float = 1
    read_scale: float = 1
    linked_switch: str | None = None
    disable_threshold: float = 100


SWITCH_PARAMS: dict[str, SwitchParamConfig] = {
    PLANT_FEED_IN_LIMIT_SWITCH: SwitchParamConfig(
        name_suffix="Feed-in Limit",
        param_code=PARAM_FEED_IN_LIMITATION,
        on_values={"default": "1", 1: "170"},
        off_values={"default": "0", 1: "85"},
        linked_number=PLANT_FEED_IN_LIMIT_NUMBER,
    ),
}

NUMBER_PARAMS: dict[str, NumberParamConfig] = {
    PLANT_FEED_IN_LIMIT_NUMBER: NumberParamConfig(
        name_suffix="Feed-in Limit Ratio",
        param_code=PARAM_FEED_IN_LIMITATION_RATIO,
        min=0,
        max=100,
        step=0.1,
        unit="%",
        write_scale=10,
        linked_switch=PLANT_FEED_IN_LIMIT_SWITCH,
        disable_threshold=100,
    ),
}

# All param codes to read during coordinator updates
READBACK_PARAM_CODES = [PARAM_FEED_IN_LIMITATION, PARAM_FEED_IN_LIMITATION_RATIO]
