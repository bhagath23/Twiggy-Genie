from dataclasses import dataclass
from math import asin, ceil, cos, isfinite, radians, sin, sqrt
import os


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    a = sin(radians(lat2-lat1)/2)**2 + cos(radians(lat1))*cos(radians(lat2))*sin(radians(lon2-lon1)/2)**2
    return 6371.0088 * 2 * asin(sqrt(min(1.0, max(0.0, a))))


@dataclass(frozen=True)
class Delivery:
    road_multiplier: float
    speed_kmh: float

    @classmethod
    def configured(cls) -> "Delivery":
        values = (float(os.getenv("ROAD_DISTANCE_MULTIPLIER", "1.2")),
                  float(os.getenv("DELIVERY_SPEED_KMH", "25")))
        if not all(isfinite(v) and v > 0 for v in values):
            raise ValueError("ETA settings must be positive finite numbers")
        return cls(*values)

    def travel_minutes(self, distance_km: float) -> int:
        return ceil(distance_km * self.road_multiplier * 60 / self.speed_kmh)
