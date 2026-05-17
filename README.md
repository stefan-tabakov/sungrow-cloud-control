# Sungrow Cloud Control

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

Home Assistant custom integration for controlling Sungrow solar plants via the iSolarCloud V2 API.

## Features

- **Plant On/Off Switch** — Turn solar plants on and off
- **Power Limit Slider** — Set feed-in power limitation (0–100%)
- **OAuth2 Authentication** — Secure token-based access to iSolarCloud API
- **Multi-region Support** — Works with all iSolarCloud server regions

## Prerequisites

1. A Sungrow iSolarCloud developer account
2. Create an application at [developer-api.isolarcloud.com](https://developer-api.isolarcloud.com/)
3. Obtain your **App Key**, **Secret Key**, and **Application ID**

## Installation

### HACS (Recommended)

1. Open HACS in Home Assistant
2. Click the three dots menu → **Custom repositories**
3. Add this repository URL and select **Integration** as the category
4. Click **Download**
5. Restart Home Assistant

### Manual

1. Copy the `sungrow_cloud_control` folder to your `custom_components` directory
2. Restart Home Assistant

## Configuration

1. Go to **Settings → Devices & Services → Add Integration**
2. Search for **Sungrow Cloud Control**
3. Enter your iSolarCloud API credentials
4. Complete the OAuth2 authorization flow

## Entities

| Entity | Type | Description |
|--------|------|-------------|
| `{plant_name} On/Off` | Switch | Turn plant on/off |
| `{plant_name} Power Limit` | Number | Set power limit percentage (0–100%) |

## API Reference

This integration uses the Sungrow iSolarCloud V2 API with the following endpoints:

- **Plant List** — `/openapi/platform/queryPowerStationList`
- **Plant Detail** — `/openapi/platform/getPowerStationDetail`
- **Device List** — `/openapi/platform/getDeviceListByPsId`
- **Parameter Setting** — `/openapi/platform/paramSetting`

## License

This project is provided as-is for personal use.
