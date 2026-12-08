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


class LedgerSubmitRequest(BaseModel):
    """Admit one sample batch into the ledger.

    Either reference an existing sample run (the canonical sample-window entry)
    or supply a full window; the latter is materialized through the same
    sample pipeline before the ledger cell is built.
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="allow")

    run_id: int | None = Field(default=None, ge=1)
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    label_cutoff: AwareDatetime | None = None
    idempotency_key: str | None = Field(default=None, min_length=3, max_length=64)

    @model_validator(mode="after")
    def validate_target(self):
        if self.run_id is None:
            if self.starts_at is None or self.ends_at is None or self.label_cutoff is None:
                raise ValueError("须提供 run_id，或完整的 starts_at/ends_at/label_cutoff 窗口参数")
            if not self.starts_at < self.ends_at <= self.label_cutoff:
                raise ValueError("窗口起点须早于终点，标签截点不能早于窗口终点")
            if self.ends_at - self.starts_at > timedelta(days=31):
                raise ValueError("单次样本窗口最多 31 天")
        return self


class LedgerPolicyRequest(BaseModel):
    """Museum decision: month-end corrections stay in the exposure month or
    move to the month of the correction record."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="allow")

    correction_attribution: str | None = None
    mode: str | None = None
    policy: str | None = None
    month_policy: str | None = None
    rule: str | None = None
    value: str | None = None


class MonthlyReportRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="allow")

    period: str | None = None
    month: str | None = None
    yyyy_mm: str | None = None


class LedgerIngestRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="allow")

    limit: int = Field(default=100, ge=1, le=500)
    run_ids: list[int] | None = Field(default=None, max_length=500)
