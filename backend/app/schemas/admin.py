from datetime import datetime
from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator, model_validator


class AdminUserOut(BaseModel):
    id: str
    email: str
    full_name: str
    role: str
    status: str
    created_at: datetime
    plan_name: Optional[str] = None
    storage_bytes_used: int = 0

    class Config:
        from_attributes = True


class AdminUserListResponse(BaseModel):
    items: List[AdminUserOut]
    total: int
    page: int
    limit: int


class AdminUserUpdateRequest(BaseModel):
    status: Optional[Literal["active", "suspended"]] = Field(
        None,
        description="Trạng thái tài khoản: active hoặc suspended",
        example="suspended"
    )
    role: Optional[Literal["user", "admin"]] = Field(
        None,
        description="Vai trò người dùng: user hoặc admin",
        example="user"
    )

    @model_validator(mode="after")
    def ensure_at_least_one_field(self):
        if self.status is None and self.role is None:
            raise ValueError("Phải cung cấp ít nhất một trường (status hoặc role) để cập nhật.")
        return self


class AdminStatsResponse(BaseModel):
    total_users: int
    active_users: int
    total_files: int
    total_storage_bytes: int
    total_revenue: float
    expected_monthly_revenue: int
    users_by_plan: Dict[str, int]


class AdminPlanOut(BaseModel):
    """
    Schema gói dịch vụ cho Admin.
    Lưu ý: price_per_extra_gb == 0 nghĩa là gói không được phép vượt quota (can_overage = False).
    """
    id: str
    name: str
    quota_gb: int
    max_quota_gb: int
    price_month: int
    price_per_extra_gb: int
    can_overage: bool
    is_active: bool
    active_subscribers: int = 0

    class Config:
        from_attributes = True


class AdminPlanCreateRequest(BaseModel):
    id: str = Field(..., min_length=1, max_length=50, example="enterprise")
    name: str = Field(..., min_length=1, max_length=50, example="Enterprise")
    quota_gb: int = Field(..., ge=1, le=100000, example=500)
    price_month: int = Field(0, ge=0, example=500000)
    price_per_extra_gb: int = Field(
        0,
        ge=0,
        description="Đơn giá vượt mức (VND/GB/tháng). Giá trị 0 nghĩa là không cho phép vượt quota.",
        example=3000,
    )
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Tên gói không được để trống.")
        return cleaned


class AdminPlanUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=50)
    quota_gb: Optional[int] = Field(None, ge=1, le=100000)
    price_month: Optional[int] = Field(None, ge=0)
    price_per_extra_gb: Optional[int] = Field(
        None,
        ge=0,
        description="Đơn giá vượt mức (VND/GB/tháng). Giá trị 0 nghĩa là không cho phép vượt quota.",
    )
    is_active: Optional[bool] = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Tên gói không được để trống.")
        return cleaned


class AdminPlanDeleteResponse(BaseModel):
    message: str
    action: Literal["deactivated", "deleted"]
