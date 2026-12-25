"""Normalized record schemas (architecture.md §5.3).

These are the only shapes that leave the normalizer. Anything not declared
here (returns, NAV history, ranks, ratings, peer comparisons) is never copied
from the raw pages, so it cannot reach the index.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SchemeFacts(_Strict):
    scheme_id: str = Field(min_length=1)            # "hdfc-mid-cap"
    scheme_name: str = Field(min_length=1)          # "HDFC Mid Cap Fund Direct Growth"
    amc: Literal["HDFC Mutual Fund"]
    plan_type: str                                  # "Direct"
    category: str                                   # "Equity"
    sub_category: str                               # "Mid Cap", "ELSS", ...
    expense_ratio_pct: float | None = Field(default=None, ge=0, le=5)
    expense_ratio_as_on: date | None = None
    exit_load: str | None = None
    min_sip: int | None = Field(default=None, gt=0)       # INR
    min_lumpsum: int | None = Field(default=None, gt=0)   # INR
    # Added after inspecting the data: some schemes (e.g. HDFC Defence Fund)
    # accept SIP only, and report min lump sum as 0.
    sip_allowed: bool | None = None
    lumpsum_allowed: bool | None = None
    lock_in: str | None = None                      # "3 years" / None
    riskometer: str | None = None                   # current, from return_stats
    benchmark: str | None = None
    fund_managers: list[str] = Field(default_factory=list)
    launch_date: date | None = None
    stamp_duty: str | None = None
    objective: str | None = None
    official_links: dict[str, HttpUrl] = Field(default_factory=dict)  # scheme_page, brochure, sid, ...
    source_url: HttpUrl                             # the page this record came from
    fetched_at: datetime                            # UTC, set by scraper

    @field_validator("fetched_at")
    @classmethod
    def _must_be_aware(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("fetched_at must be timezone-aware (UTC)")
        return v


class ProcessDoc(_Strict):
    doc_id: str = Field(min_length=1)               # "kfintech-cas"
    title: str = Field(min_length=1)
    text: str = Field(min_length=1)                 # cleaned visible text, headings as "## ..."
    source_url: HttpUrl
    fetched_at: datetime
    origin: Literal["scrape", "curated"] = "scrape"
