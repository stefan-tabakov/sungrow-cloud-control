from dataclasses import dataclass


@dataclass(frozen=True)
class Plant:
    id: str
    name: str
    capacity: float


def create_plant(data: dict) -> Plant:
    """Create Plant from raw iSolarCloud V2 API data."""
    return Plant(
        id=str(data.get("ps_id", "")),
        name=str(data.get("ps_name", "")),
        capacity=float(data.get("install_power", 0)),
    )
