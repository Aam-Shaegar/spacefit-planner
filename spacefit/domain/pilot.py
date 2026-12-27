from math import hypot, sqrt
from statistics import NormalDist

from pydantic import Field

from spacefit.domain.model import Value
from spacefit.domain.widget import Trial


class Cohort(Value):
    observed: int = Field(default=0, ge=0)
    attended: int = Field(default=0, ge=0)
    cancelled: int = Field(default=0, ge=0)
    complaints: int = Field(default=0, ge=0)
    minutes: int = Field(default=0, ge=0)

    @property
    def rate(self) -> float:
        return self.attended / self.observed


class Difference(Value):
    change: float
    lower: float
    upper: float
    incremental_cost: int | None
    cheaper: bool | None


class Analysis(Value):
    standard: Cohort
    widget: Cohort
    difference: Difference | None


def wilson(data: Cohort) -> tuple[float, float]:
    z = NormalDist().inv_cdf(0.975)
    n = data.observed
    p = data.rate
    midpoint = (data.attended + z * z / 2) / (n + z * z)
    radius = z * sqrt(n * p * (1 - p) + z * z / 4) / (n + z * z)
    return max(0, midpoint - radius), min(1, midpoint + radius)


def analyse(trial: Trial, standard: Cohort, widget: Cohort) -> Analysis:
    comparison = None
    if min(standard.observed, widget.observed) >= trial.target_per_arm:
        delta = widget.rate - standard.rate
        lo, hi = wilson(widget)
        low_control, high_control = wilson(standard)
        extra = widget.attended * standard.observed - standard.attended * widget.observed
        cost = None
        cheaper = None
        if extra > 0 and trial.expense is not None:
            scaled = trial.expense * standard.observed
            cost = (scaled + extra // 2) // extra
            if trial.benchmark is not None:
                cheaper = scaled < trial.benchmark * extra
        comparison = Difference(
            change=delta,
            lower=delta - hypot(widget.rate - lo, high_control - standard.rate),
            upper=delta + hypot(hi - widget.rate, standard.rate - low_control),
            incremental_cost=cost,
            cheaper=cheaper,
        )
    return Analysis(standard=standard, widget=widget, difference=comparison)
