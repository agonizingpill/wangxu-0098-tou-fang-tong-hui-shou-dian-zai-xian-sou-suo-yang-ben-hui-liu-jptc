"""Validate version, traffic, query and feedback vocabulary."""

from datetime import timedelta
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class Material(StrEnum):
    GLASS = "glass"
    PAPER = "paper"
    FABRIC = "fabric"
    METAL = "metal"


class Route(StrEnum):
    PRIMARY = "primary"
    FALLBACK = "fallback"


class Outcome(StrEnum):
    ACCEPTED = "accepted"
    DECLINED = "declined"


class RequestModel(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class PointRevision(RequestModel):
    effective_at: AwareDatetime
    materials: set[Material] = Field(min_length=1, max_length=4)
    opens: int = Field(ge=0, le=1439)
    closes: int = Field(ge=1, le=1440)
    intake_score: int = Field(ge=0, le=100)
    active: bool

    @model_validator(mode="after")
    def validate_hours(self):
        if self.opens >= self.closes:
            raise ValueError("闭点分钟数须大于开放分钟数")
        return self


class PolicyChange(RequestModel):
    mode: Route
    rationale: str = Field(min_length=2, max_length=160)


class SearchInput(RequestModel):
    event_at: AwareDatetime
    material: Material
    grid_x: int = Field(ge=0, le=99)
    grid_y: int = Field(ge=0, le=99)
    maximum_distance: int = Field(default=20, ge=1, le=99)
    max_results: int = Field(default=4, ge=1, le=10)


class FeedbackInput(RequestModel):
    point_code: str = Field(pattern=r"^[A-Z][A-Z0-9-]{2,19}$")
    revision_id: int = Field(ge=1)
    observed_at: AwareDatetime
    outcome: Outcome
    note: str = Field(min_length=2, max_length=160)
    supersedes: int | None = Field(default=None, ge=1)


class SampleWindow(RequestModel):
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    label_cutoff: AwareDatetime

    @model_validator(mode="after")
    def validate_bounds(self):
        if not self.starts_at < self.ends_at <= self.label_cutoff:
            raise ValueError("窗口起点须早于终点，标签截点不能早于窗口终点")
        if self.ends_at - self.starts_at > timedelta(days=31):
            raise ValueError("单次样本窗口最多 31 天")
        return self
