from datetime import datetime
from typing import List, Optional, Literal
from pydantic import BaseModel, Field

class AdminUserOut(BaseModel):
    id: str
    email: str
    full_name: str
    role: str
    status: str
    created_at: datetime

    class Config:
        from_attributes = True

class AdminUserListResponse(BaseModel):
    items: List[AdminUserOut]
    total: int
    page: int
    limit: int

class AdminUserUpdateRequest(BaseModel):
    status: Optional[Literal["active", "inactive", "suspended"]] = Field(
        None,
        description="Trạng thái tài khoản: active, inactive hoặc suspended",
        example="suspended"
    )
    role: Optional[Literal["user", "admin"]] = Field(
        None,
        description="Vai trò người dùng: user hoặc admin",
        example="user"
    )

class AdminStatsResponse(BaseModel):
    total_users: int
    active_users: int
    total_files: int
    total_storage_bytes: int
    total_revenue: float

class AdminPlanOut(BaseModel):
    id: str
    name: str
    quota_gb: int
    price_month: float
    price_per_extra_gb: float
    price_per_egress_gb: float
    is_active: bool

    class Config:
        from_attributes = True

class AdminPlanCreateRequest(BaseModel):
    id: str = Field(..., min_length=1, max_length=50, example="enterprise")
    name: str = Field(..., min_length=1, max_length=50, example="Enterprise")
    quota_gb: int = Field(..., ge=0, example=500)
    price_month: float = Field(0, ge=0, example=500000)
    price_per_extra_gb: float = Field(0, ge=0, example=1500)
    price_per_egress_gb: float = Field(0, ge=0, example=800)
    is_active: bool = True

class AdminPlanUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=50)
    quota_gb: Optional[int] = Field(None, ge=0)
    price_month: Optional[float] = Field(None, ge=0)
    price_per_extra_gb: Optional[float] = Field(None, ge=0)
    price_per_egress_gb: Optional[float] = Field(None, ge=0)
    is_active: Optional[bool] = None
