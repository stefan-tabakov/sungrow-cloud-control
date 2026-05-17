import logging
import time
import voluptuous as vol
from aiohttp import web
from homeassistant import config_entries
from homeassistant.components.http import HomeAssistantView
from homeassistant.helpers.network import get_url

from .api import SungrowApiClient, SungrowApiException
from .const import DOMAIN, SERVERS, DEFAULT_REGION
from .device import Device, create_device
from .oauth2_helper import create_oauth2_implementation, ConfigFlowEntry, ConfigFlowOAuth2Session

# Control device selection priority: comm module (22) > data logger (9) > inverter (1)
_CONTROL_DEVICE_PRIORITY = {22: 1, 9: 2}


def _select_control_device(devices: list[Device]) -> Device:
    """Select the recommended control device from a list of plant devices.

    Priority: comm module (22) > data logger (9) > inverter (1) > first device.
    """
    control_device = None
    control_priority = 999
    first_inverter = None

    for d in devices:
        prio = _CONTROL_DEVICE_PRIORITY.get(d.type)
        if prio is not None and prio < control_priority:
            control_device = d
            control_priority = prio
        elif d.type == 1 and first_inverter is None:
            first_inverter = d

    return control_device or first_inverter or devices[0]


_LOGGER = logging.getLogger(__name__)

CALLBACK_PATH = "/api/sungrow_cloud_control/callback"


class SungrowAuthCallbackView(HomeAssistantView):
    """Handle the OAuth2 callback from Sungrow iSolarCloud.

    Sungrow does not return the 'state' parameter in the callback,
    so we use a custom view instead of HA's built-in /auth/external/callback.
    The callback page uses window.opener.postMessage to send the code
    back to the HA frontend, which then continues the config flow via WebSocket.
    """

    url = CALLBACK_PATH
    name = "api:sungrow_cloud_control:callback"
    requires_auth = False

    async def get(self, request):
        """Handle the OAuth callback from Sungrow."""
        code = request.query.get("code", "")

        if not code:
            return web.Response(
                text="<html><body>"
                     "<h1>Authorization failed</h1>"
                     "<p>No authorization code received from iSolarCloud.</p>"
                     "</body></html>",
                content_type="text/html",
                status=400,
            )

        hass = request.app["hass"]
        flow_id = hass.data.get(f"{DOMAIN}_auth_flow_id")

        if not flow_id:
            _LOGGER.error("No active auth flow - cannot continue config flow")
            return web.Response(
                text="<html><body>"
                     "<h1>Authorization Error</h1>"
                     "<p>Config flow session expired. Please restart the setup.</p>"
                     "</body></html>",
                content_type="text/html",
                status=400,
            )

        hass.data[f"{DOMAIN}_auth_code_{flow_id}"] = code
        _LOGGER.info("Stored authorization code for flow %s", flow_id)

        await hass.config_entries.flow.async_configure(
            flow_id=flow_id,
            user_input={"code": code}
        )

        html = """<html><body>
            <h1>Authorization successful!</h1>
            <p>You can close this window.</p>
            <script>window.close()</script>
            </body></html>"""

        return web.Response(text=html, content_type="text/html")


class SungrowCloudControlFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Sungrow Cloud Control.

    Each config entry represents a single plant.
    Uses a custom callback view because Sungrow's OAuth2 does not return
    the 'state' parameter, which breaks HA's standard OAuth2 handler.
    Step 1: Collect API credentials (or reuse from existing entry).
    Step 2: Redirect to iSolarCloud for authorization (skipped if token reused).
    Step 3: Exchange code for token.
    Step 4: Select a single plant to add.
    """

    VERSION = 2

    def __init__(self):
        """Initialize the flow."""
        self._user_input = None
        self._implementation = None
        self._auth_code = None
        self._token = None
        self._api = None
        self._plant_id = None
        self._plant_name = None

    def _find_existing_token(self, appkey: str) -> dict | None:
        """Find a valid token from an existing config entry with the same appkey."""
        for entry in self._async_current_entries():
            if entry.data.get("appkey") == appkey:
                token = entry.data.get("token")
                if token and token.get("access_token"):
                    return token
        return None

    def _get_configured_plant_ids(self) -> set[str]:
        """Get plant IDs already configured across all entries."""
        return {
            entry.data["plant_id"]
            for entry in self._async_current_entries()
            if "plant_id" in entry.data
        }

    def _create_api_client(self) -> SungrowApiClient:
        """Create an API client using ConfigFlowOAuth2Session."""
        entry = ConfigFlowEntry(self._token)
        session = ConfigFlowOAuth2Session(self.hass, entry, self._implementation)
        return SungrowApiClient(
            self.hass,
            appkey=self._user_input["appkey"],
            secret_key=self._user_input["secret_key"],
            region=self._user_input["region"],
            session=session,
        )

    async def async_step_user(self, user_input=None):
        """Step 1: Collect Sungrow app credentials."""
        if user_input is not None:
            self._user_input = user_input

            self._implementation = create_oauth2_implementation(
                self.hass,
                appkey=user_input["appkey"],
                secret_key=user_input["secret_key"],
                application_id=user_input["application_id"],
                cloud_id=user_input["cloud_id"],
                region=user_input["region"],
                redirect_uri=user_input["redirect_uri"],
            )

            # Reuse token from existing entry with same appkey (skip OAuth2)
            existing_token = self._find_existing_token(user_input["appkey"])
            if existing_token:
                self._token = existing_token
                self._api = self._create_api_client()
                _LOGGER.info("Reusing existing token for appkey %s", user_input["appkey"])
                return await self.async_step_select_plant()

            return await self.async_step_authorize()

        # Compute default redirect URI pointing to our custom callback
        try:
            base_url = get_url(self.hass, allow_external=True, prefer_external=True)
        except Exception:
            base_url = "https://<your-ha-url>"
        default_redirect = f"{base_url}{CALLBACK_PATH}"

        region_options = {k: v["name"] for k, v in SERVERS.items()}

        # Pre-fill from existing entry if available
        defaults = {}
        for entry in self._async_current_entries():
            if entry.data.get("appkey"):
                defaults = entry.data
                break

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required("appkey", default=defaults.get("appkey", "")): str,
                vol.Required("secret_key", default=defaults.get("secret_key", "")): str,
                vol.Required("application_id", default=defaults.get("application_id", "")): str,
                vol.Required("cloud_id", default=defaults.get("cloud_id", "")): str,
                vol.Required("region", default=defaults.get("region", DEFAULT_REGION)): vol.In(region_options),
                vol.Required("redirect_uri", default=defaults.get("redirect_uri", default_redirect)): str,
            }),
        )

    async def async_step_authorize(self, user_input=None):
        """Step 2: Redirect user to iSolarCloud for authorization."""
        if user_input is not None:
            # Code received from callback view via async_configure
            self._auth_code = user_input.get("code", "").strip()
            _LOGGER.info("Retrieved authorization code from callback view")
            return self.async_external_step_done(next_step_id="finish")

        # Only one auth flow at a time (Sungrow doesn't return OAuth state)
        if self.hass.data.get(f"{DOMAIN}_auth_flow_id"):
            return self.async_abort(reason="auth_in_progress")

        # Register callback view if not already done
        if f"{DOMAIN}_callback_view" not in self.hass.data:
            self.hass.http.register_view(SungrowAuthCallbackView())
            self.hass.data[f"{DOMAIN}_callback_view"] = True

        # Store flow_id so callback view can signal this flow
        self.hass.data[f"{DOMAIN}_auth_flow_id"] = self.flow_id

        # Generate authorize URL and redirect user to iSolarCloud
        authorize_url = await self._implementation.async_generate_authorize_url(
            self.flow_id
        )

        return self.async_external_step(step_id="authorize", url=authorize_url)

    def async_remove(self) -> None:
        """Clean up when flow is removed (completed, aborted, or abandoned)."""
        if self.hass.data.get(f"{DOMAIN}_auth_flow_id") == self.flow_id:
            self.hass.data.pop(f"{DOMAIN}_auth_flow_id", None)
        self.hass.data.pop(f"{DOMAIN}_auth_code_{self.flow_id}", None)
        self.hass.data.pop(f"{DOMAIN}_plants_{self.flow_id}", None)
        self.hass.data.pop(f"{DOMAIN}_devices_{self.flow_id}", None)

    async def async_step_finish(self, user_input=None):
        """Step 3: Exchange authorization code for token, then proceed to plant selection."""

        if not self._auth_code:
            return self.async_abort(reason="no_code")

        try:
            token_data = await self._implementation.async_resolve_external_data(
                {"code": self._auth_code}
            )

            if "expires_at" not in token_data and "expires_in" in token_data:
                token_data["expires_at"] = time.time() + token_data["expires_in"]
            elif "expires_at" not in token_data:
                token_data["expires_at"] = time.time() + 172799

            self._token = token_data
            self._api = self._create_api_client()
            return await self.async_step_select_plant()

        except Exception as exc:
            _LOGGER.error("Token exchange failed: %s", exc)
            return self.async_abort(reason="invalid_token")

    async def async_step_select_plant(self, user_input=None):
        """Step 4: Select a single plant to configure."""
        if user_input is not None:
            plant_id = user_input["plant_id"]

            # Set unique_id to prevent duplicate plant entries
            await self.async_set_unique_id(f"{self._user_input['appkey']}_{plant_id}")
            self._abort_if_unique_id_configured()

            # Store selection for subsequent steps
            plant_name = self.hass.data.get(
                f"{DOMAIN}_plants_{self.flow_id}", {}
            ).get(plant_id, f"Plant {plant_id}")

            self._plant_id = plant_id
            self._plant_name = plant_name

            return await self.async_step_select_device()

        # Fetch available plants
        try:
            plants_data = await self._api.get_plants()
        except SungrowApiException as exc:
            _LOGGER.error("Failed to fetch plants: %s", exc)
            return self.async_abort(reason="cannot_connect")

        if not plants_data:
            return self.async_abort(reason="no_plants")

        # Build plant map and filter out already-configured plants
        configured_ids = self._get_configured_plant_ids()
        available_plants = {
            str(p["ps_id"]): p.get("ps_name", f"Plant {p['ps_id']}")
            for p in plants_data
            if str(p.get("ps_id", "")) not in configured_ids
        }

        if not available_plants:
            return self.async_abort(reason="all_plants_configured")

        # Store plant names for retrieval after selection
        self.hass.data[f"{DOMAIN}_plants_{self.flow_id}"] = available_plants

        return self.async_show_form(
            step_id="select_plant",
            data_schema=vol.Schema({
                vol.Required("plant_id"): vol.In(available_plants),
            }),
        )

    async def async_step_select_device(self, user_input=None):
        """Step 5: Select the control device for the plant."""
        if user_input is not None:
            return self.async_create_entry(
                title=f"Sungrow - {self._plant_name}",
                data={
                    "auth_implementation": DOMAIN,
                    "token": self._token,
                    "appkey": self._user_input["appkey"],
                    "secret_key": self._user_input["secret_key"],
                    "application_id": self._user_input["application_id"],
                    "cloud_id": self._user_input["cloud_id"],
                    "region": self._user_input["region"],
                    "redirect_uri": self._user_input["redirect_uri"],
                    "plant_id": self._plant_id,
                    "plant_name": self._plant_name,
                    "device_uuid": user_input["device_uuid"],
                },
            )

        # Fetch devices for the selected plant
        try:
            raw_devices = await self._api.get_plant_devices(self._plant_id)
        except SungrowApiException as exc:
            _LOGGER.error("Failed to fetch devices for plant %s: %s", self._plant_id, exc)
            return self.async_abort(reason="cannot_connect")

        if not raw_devices:
            return self.async_abort(reason="no_devices")

        # Convert to Device objects for selection logic
        devices = [create_device(d) for d in raw_devices]

        # Determine recommended default using priority logic
        recommended = _select_control_device(devices)

        # Build dropdown options
        device_options = {}
        for d in devices:
            label = f"{d.name} ({d.model})" if d.model else d.name
            device_options[d.uuid] = label

        self.hass.data[f"{DOMAIN}_devices_{self.flow_id}"] = device_options

        return self.async_show_form(
            step_id="select_device",
            data_schema=vol.Schema({
                vol.Required("device_uuid", default=recommended.uuid): vol.In(device_options),
            }),
        )
