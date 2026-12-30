from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field


class PlanOut(BaseModel):
    id: str
    name: str
    quota_gb: int
    max_quota_gb: int
    price_month: int
    price_per_extra_gb: int
    can_overage: bool
    is_active: bool


class UsageResponse(BaseModel):
    plan_name: str
    storage_bytes_used: int
    storage_quota_bytes: int
    storage_max_bytes: int
    storage_overage_bytes: int
    storage_remaining_bytes: int
    percent_used: float
    can_overage: bool


class SubscriptionOut(BaseModel):
    plan_id: str
    plan_name: str
    status: str
    start_date: Optional[datetime] = None


class SubscriptionChangeRequest(BaseModel):
    plan_id: str = Field(..., min_length=1, max_length=50, example="basic")
