import logging
from typing import Any, Dict, Optional
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.billing import Plan
from app.models.identity import User
from app.services.storage_service import get_used_storage, get_user_active_plan

logger = logging.getLogger(__name__)

BYTES_PER_GB = 1024 ** 3  # 1,073,741,824 bytes


def get_active_plan(user: User, db: Session) -> Plan:
    """
    Lấy gói dịch vụ đang active của người dùng thông qua get_user_active_plan.
    """
    return get_user_active_plan(db=db, user_id=user.id)


def get_quota_status(
    user: User,
    db: Session,
    exclude_file_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Nguồn chân lý duy nhất (single source of truth) cho mọi thông số quota của người dùng.
    """
    plan = get_active_plan(user=user, db=db)
    used_bytes = get_used_storage(db=db, user_id=user.id, exclude_file_id=exclude_file_id)

    can_overage = float(plan.price_per_extra_gb or 0) > 0
    quota_bytes = int(plan.quota_gb) * BYTES_PER_GB
    max_bytes = (
        quota_bytes * settings.OVERAGE_MAX_RATIO if can_overage else quota_bytes
    )
    overage_bytes = max(0, used_bytes - quota_bytes)
    remaining_bytes = max(0, max_bytes - used_bytes)
    percent_used = round((used_bytes / quota_bytes) * 100, 2) if quota_bytes > 0 else 0.0

    return {
        "plan_id": plan.id,
        "plan_name": plan.name,
        "quota_bytes": quota_bytes,
        "max_bytes": max_bytes,
        "used_bytes": used_bytes,
        "overage_bytes": overage_bytes,
        "remaining_bytes": remaining_bytes,
        "percent_used": percent_used,
        "can_overage": can_overage,
    }


def can_upload(
    user: User,
    size: int,
    db: Session,
    exclude_file_id: Optional[str] = None,
) -> bool:
    """
    Kiểm tra người dùng có được phép upload tệp kích thước `size` (bytes) hay không.
    - Cho phép nếu used_bytes + size <= max_bytes (lấy từ get_quota_status).
    - Nếu vượt quá -> ném HTTP 403 với thông báo phân biệt gói Free và gói trả phí.
    """
    if size < 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Kích thước tệp không hợp lệ.",
        )

    # TODO: Plug in is_in_debt(user) check here when billing debt enforcement is implemented.

    quota_status = get_quota_status(user=user, db=db, exclude_file_id=exclude_file_id)
    if quota_status["used_bytes"] + size > quota_status["max_bytes"]:
        if not quota_status["can_overage"]:
            detail = "đã hết dung lượng gói Free, hãy nâng cấp"
        else:
            detail = "đã đạt giới hạn tối đa của gói, hãy nâng cấp lên gói cao hơn"
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
        )

    return True
