from dataclasses import dataclass


@dataclass(frozen=True)
class Device:
    uuid: str
    sn: str
    type: int
    name: str
    model: str


def create_device(data: dict) -> Device:
    """Create Device from raw iSolarCloud V2 API device data."""
    return Device(
        uuid=str(data.get("uuid", "")),
        sn=str(data.get("device_sn", "")),
        type=int(data.get("device_type", 0)),
        name=data.get("device_name", ""),
        model=data.get("device_model_code", ""),
    )
