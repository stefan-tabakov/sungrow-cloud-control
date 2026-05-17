"""OAuth2 Helper for Sungrow Cloud Control.

Implements a custom OAuth2 flow for the Sungrow iSolarCloud V2 API.
The Sungrow API uses OAuth2 authorization code flow with:
- Authorize URL: {web_portal}/#/authorized-app?applicationId={app_id}&redirectUrl={redirect_uri}
- Token URL: {gateway}/openapi/apiManage/token
- Refresh URL: {gateway}/openapi/apiManage/refreshToken

Token exchange uses grant_type=authorization_code with code and redirect_uri.
Token refresh sends refresh_token in the body.
"""

import logging
import time
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.helpers.config_entry_oauth2_flow import OAuth2Session
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import SERVERS, TOKEN_PATH, REFRESH_TOKEN_PATH, AUTHORIZE_PATH

_LOGGER = logging.getLogger(__name__)


def create_oauth2_implementation(
    hass: HomeAssistant,
    appkey: str,
    secret_key: str,
    application_id: str,
    cloud_id: str,
    region: str,
    redirect_uri: str,
) -> "SungrowOAuth2Implementation":
    """Factory method to create a SungrowOAuth2Implementation.

    Centralizes creation so config_flow.py and __init__.py use the same logic.
    """
    from .const import DOMAIN
    return SungrowOAuth2Implementation(
        hass,
        DOMAIN,
        appkey=appkey,
        secret_key=secret_key,
        application_id=application_id,
        cloud_id=cloud_id,
        region=region,
        redirect_uri=redirect_uri,
    )


class SungrowOAuth2Implementation(config_entry_oauth2_flow.AbstractOAuth2Implementation):
    """Sungrow iSolarCloud OAuth2 implementation.
    
    Unlike standard OAuth2, Sungrow uses:
    - POST body (not Basic auth header) for token exchange
    - appkey in body for all requests
    - x-access-key header with the secret key
    - Custom authorize URL with applicationId parameter
    - Custom token/refresh endpoints under /openapi/apiManage/
    """

    def __init__(
        self,
        hass: HomeAssistant,
        domain: str,
        appkey: str,
        secret_key: str,
        application_id: str,
        cloud_id: str,
        region: str,
        redirect_uri: str,
    ) -> None:
        """Initialize Sungrow OAuth2 implementation."""
        self.hass = hass
        self._domain = domain
        self._appkey = appkey
        self._secret_key = secret_key
        self._application_id = application_id
        self._cloud_id = cloud_id
        self._region = region
        self._redirect_uri = redirect_uri

        server = SERVERS.get(region, SERVERS["eu"])
        self._gateway_url = server["gateway"]
        self._web_url = server["web"]

        _LOGGER.info(
            "SungrowOAuth2Implementation initialized: region=%s, gateway=%s, web=%s",
            region, self._gateway_url, self._web_url,
        )

    @property
    def name(self) -> str:
        """Name of the implementation."""
        return self._domain

    @property
    def domain(self) -> str:
        """Domain that is providing the implementation."""
        return self._domain

    @property
    def redirect_uri(self) -> str:
        """Return the redirect URI."""
        return self._redirect_uri

    @property
    def extra_authorize_data(self) -> dict:
        """Extra data for the authorize URL."""
        return {}

    async def async_generate_authorize_url(self, flow_id: str) -> str:
        """Generate the Sungrow authorize URL.
        
        Format: {web}/#/authorized-app?cloudId={cloud_id}&applicationId={app_id}&redirectUrl={redirect_uri}
        """
        authorize_url = (
            f"{self._web_url}{AUTHORIZE_PATH}"
            f"?cloudId={self._cloud_id}"
            f"&applicationId={self._application_id}"
            f"&redirectUrl={self._redirect_uri}"
        )
        _LOGGER.info("Generated Sungrow authorize URL: %s", authorize_url)
        return authorize_url

    async def _make_token_request(
        self, url: str, payload: dict, fallback_refresh_token: str = None
    ) -> dict:
        """Make a token API request (exchange or refresh).
        
        Args:
            url: Full URL to the token endpoint
            payload: JSON payload to send
            fallback_refresh_token: Refresh token to use if not in response (for refresh only)
        
        Returns:
            Token dictionary with access_token, refresh_token, expires_in, expires_at
        """
        headers = {
            "Content-Type": "application/json",
            "x-access-key": self._secret_key,
        }

        session = async_get_clientsession(self.hass)
        resp = await session.post(url, json=payload, headers=headers)

        if resp.status != 200:
            error_text = await resp.text()
            raise ValueError(f"Token request failed (status {resp.status}): {error_text}")

        res = await resp.json()

        result_code = res.get("result_code")
        if result_code is not None and str(result_code) != "1":
            result_msg = res.get("result_msg", "Unknown error")
            raise ValueError(f"Token request error: {result_msg}")

        result_data = res.get("result_data", {})
        access_token = result_data.get("access_token")
        refresh_token = result_data.get("refresh_token", fallback_refresh_token)
        expires_in = result_data.get("expires_in", 172799)

        if not access_token:
            raise ValueError("No access_token in response")

        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": result_data.get("token_type", "bearer"),
            "expires_in": expires_in,
            "expires_at": time.time() + expires_in,
        }

    async def async_resolve_external_data(self, external_data: dict) -> dict:
        """Resolve external data to token data.
        
        Called after the user completes authorization and is redirected back.
        external_data contains the 'code' from the callback URL.
        """
        code = external_data.get("code")
        if not code:
            raise ValueError("No authorization code received from Sungrow")

        _LOGGER.info("Exchanging authorization code for token")

        token_url = f"{self._gateway_url}{TOKEN_PATH}"
        payload = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self._redirect_uri,
            "appkey": self._appkey,
        }

        return await self._make_token_request(token_url, payload)

    async def _async_refresh_token(self, token: dict) -> dict:
        """Refresh the access token.
        
        Uses POST /openapi/apiManage/refreshToken with refresh_token in body.
        """
        refresh_token = token.get("refresh_token")
        if not refresh_token:
            raise ValueError("No refresh_token available for token refresh")

        _LOGGER.info("Refreshing Sungrow access token")

        refresh_url = f"{self._gateway_url}{REFRESH_TOKEN_PATH}"
        payload = {
            "refresh_token": refresh_token,
            "appkey": self._appkey,
        }

        return await self._make_token_request(refresh_url, payload, refresh_token)


class ConfigFlowEntry:
    """Minimal ConfigEntry stand-in for OAuth2Session during config flow.

    Provides just enough interface for OAuth2Session to read and update
    token data without a real ConfigEntry (which doesn't exist yet).
    """

    def __init__(self, token_data: dict):
        self.data = {"token": token_data}


class ConfigFlowOAuth2Session(OAuth2Session):
    """OAuth2Session for use during config flow.

    Refreshes tokens in memory only, since there is no persisted
    ConfigEntry to update via async_update_entry.
    """

    async def async_ensure_token_valid(self):
        """Ensure token is valid, refreshing in memory if needed."""
        if self.valid_token:
            return
        new_token = await self.implementation.async_refresh_token(self.token)
        self.config_entry.data["token"] = new_token
