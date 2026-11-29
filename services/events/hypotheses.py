"""Generic event records and their audit history.

This module does not infer events, associate sensor readings or estimate
physical source properties. Time bounds refer to the phenomenon, not the packet.
"""
from dataclasses import dataclass, field, replace
from datetime import datetime
from math import isfinite
from typing import Optional, Tuple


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

    def __post_init__(self):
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


@dataclass(frozen=True)
class ObservationReference:
    """Stored observation metadata, distinct from inferred event properties."""
    observation_id: int
    device_id: str
    block_part: str
    observed_peak_utc: Optional[datetime] = None


@dataclass(frozen=True)
class EventHypothesis:
    id: str
    type: str
    state: HypothesisState = field(default_factory=HypothesisState)
    history: Tuple[HypothesisRevision, ...] = ()
    observation: Optional[ObservationReference] = None

    def record_revision(self, proposed: HypothesisState, *,
                        observation_ids=(), accepted: bool, reason: str):
        """Record an externally supplied review decision without mutating history."""
        if not reason.strip():
            raise ValueError("Revision reason must not be empty")
        revision = HypothesisRevision(
            revision=len(self.history) + 1,
            observation_ids=tuple(observation_ids),
            before=self.state,
            after=proposed,
            status="accepted" if accepted else "rejected",
            reason=reason,
        )
        return replace(self, state=proposed if accepted else self.state,
                       history=self.history + (revision,))
