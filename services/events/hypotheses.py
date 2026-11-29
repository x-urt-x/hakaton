"""Generic event records and their audit history.

This module does not infer events, associate sensor readings or estimate
physical source properties. Time bounds refer to the phenomenon, not the packet.
"""
from dataclasses import dataclass, field, replace
from datetime import datetime
from math import isfinite
from typing import Optional, Tuple
from .spatial_region import SpatialRegion


@dataclass(frozen=True)
class TimeBounds:
    lower: Optional[datetime] = None
    upper: Optional[datetime] = None

    def __post_init__(self):
        for value in (self.lower, self.upper):
            if value is not None and value.utcoffset() is None:
                raise ValueError("Time bounds must be timezone-aware")
        if self.lower is not None and self.upper is not None:
            if self.lower > self.upper:
                raise ValueError("Invalid time bounds")


def _check_confidence(value):
    if value is not None and not 0 <= value <= 1:
        raise ValueError("Confidence must be in [0, 1]")


@dataclass(frozen=True)
class ParameterEstimate:
    name: str
    value: Optional[float] = None
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    unit: str = ""
    confidence: Optional[float] = None

    def __post_init__(self):
        if not self.name.strip():
            raise ValueError("Parameter name must not be empty")
        for value in (self.value, self.minimum, self.maximum):
            if value is not None and not isfinite(value):
                raise ValueError("Parameter values must be finite")
        if self.minimum is not None and self.maximum is not None:
            if self.minimum > self.maximum:
                raise ValueError("Invalid parameter bounds")
        if self.value is not None:
            if self.minimum is not None and self.value < self.minimum:
                raise ValueError("Value below minimum")
            if self.maximum is not None and self.value > self.maximum:
                raise ValueError("Value above maximum")
        _check_confidence(self.confidence)


@dataclass(frozen=True)
class HypothesisState:
    start: TimeBounds = field(default_factory=TimeBounds)
    end: TimeBounds = field(default_factory=TimeBounds)
    parameters: Tuple[ParameterEstimate, ...] = ()
    confidence: Optional[float] = None
    status: str = "draft"
    region: Optional[SpatialRegion] = None

    def __post_init__(self):
        if self.region is not None and not isinstance(self.region, SpatialRegion):
            raise TypeError("Expected SpatialRegion or None")
        object.__setattr__(self, "parameters", tuple(self.parameters))
        if self.start.lower is not None and self.end.upper is not None:
            if self.start.lower > self.end.upper:
                raise ValueError("Start cannot be later than end")
        names = [p.name for p in self.parameters]
        if len(names) != len(set(names)):
            raise ValueError("Duplicate parameter names")
        _check_confidence(self.confidence)
        if not self.status.strip():
            raise ValueError("Status must not be empty")


@dataclass(frozen=True)
class HypothesisRevision:
    revision: int
    observation_ids: Tuple[int, ...]
    before: HypothesisState
    after: HypothesisState
    status: str
    reason: str
    observation: Optional["ObservationReference"] = None
    checks: Tuple["FeatureCheck", ...] = ()
    kind: str = "review"
    reviewed_device_id: Optional[str] = None

    @property
    def device_id(self):
        if self.observation is not None:
            return self.observation.device_id
        return self.reviewed_device_id


@dataclass(frozen=True)
class FeatureCheck:
    name: str
    status: str
    reason: str
    score: Optional[float] = None

    def __post_init__(self):
        if self.name not in ("Level", "Timing", "Frequency"):
            raise ValueError("Invalid feature name")
        if self.status not in ("compatible", "conflict", "unknown"):
            raise ValueError("Invalid feature status")
        if not self.reason.strip():
            raise ValueError("Feature reason is required")
        if self.score is not None:
            if isinstance(self.score, bool) or not isfinite(self.score) or not 0 <= self.score <= 1:
                raise ValueError("Feature score must be in [0, 1]")
            if self.status == "unknown":
                raise ValueError("Unknown feature must not have a score")


@dataclass(frozen=True)
class ObservationReference:
    """Stored observation metadata, distinct from inferred event properties."""
    observation_id: int
    device_id: str
    block_part: str
    observed_peak_utc: Optional[datetime] = None
    observed_dominant_frequency_hz: Optional[float] = None
    observed_low_share: Optional[float] = None
    observed_mid_share: Optional[float] = None
    observed_high_share: Optional[float] = None


@dataclass(frozen=True)
class EventHypothesis:
    id: str
    type: str
    state: HypothesisState = field(default_factory=HypothesisState)
    history: Tuple[HypothesisRevision, ...] = ()
    observation: Optional[ObservationReference] = None

    def record_revision(self, proposed: HypothesisState, *,
                        observation_ids=(), accepted: Optional[bool], reason: str,
                        observation=None, checks=(), kind="review", reviewed_device_id=None):
        """Record an externally supplied review decision without mutating history."""
        if not reason.strip():
            raise ValueError("Revision reason must not be empty")
        if accepted is not None and type(accepted) is not bool:
            raise ValueError("Expected bool or None")
        revision = HypothesisRevision(
            revision=len(self.history) + 1,
            observation_ids=tuple(observation_ids),
            before=self.state,
            after=proposed,
            status="unknown" if accepted is None else ("accepted" if accepted else "rejected"),
            reason=reason, observation=observation, checks=tuple(checks), kind=kind,
            reviewed_device_id=reviewed_device_id,
        )
        return replace(self, state=proposed if accepted else self.state,
                       history=self.history + (revision,))
