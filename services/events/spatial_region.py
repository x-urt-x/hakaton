"""Immutable two-dimensional regions supplied by an external estimator or reviewer."""
from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class RegionCell:
    x_min: float
    y_min: float
    x_max: float
    y_max: float

    def __post_init__(self):
        for value in (self.x_min, self.y_min, self.x_max, self.y_max):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
                raise ValueError('Region coordinates must be finite numbers')
        if self.x_min > self.x_max or self.y_min > self.y_max:
            raise ValueError('Invalid region cell bounds')


@dataclass(frozen=True)
class SpatialRegion:
    """Union of closed rectangles, possibly disconnected or empty.

    EPSG:4326 uses x=longitude and y=latitude in degrees. Other frames must
    be explicitly named by the caller and use a consistent coordinate system.
    An empty union differs from an unknown region (None in HypothesisState).
    """
    coordinate_system: str
    cells: tuple[RegionCell, ...] = ()

    def __post_init__(self):
        if not isinstance(self.coordinate_system, str) or not self.coordinate_system.strip():
            raise ValueError('A coordinate system is required')
        object.__setattr__(self, 'cells', tuple(self.cells))
        for cell in self.cells:
            if not isinstance(cell, RegionCell):
                raise TypeError('Expected RegionCell')
            if self.coordinate_system == 'EPSG:4326' and not (
                -180 <= cell.x_min <= cell.x_max <= 180 and
                -90 <= cell.y_min <= cell.y_max <= 90
            ):
                raise ValueError('Invalid WGS84 bounds')

    @property
    def is_empty(self):
        return not self.cells
