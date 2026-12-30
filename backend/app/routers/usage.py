from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.identity import User
from app.schemas.plan import UsageResponse
from app.services.quota import get_quota_status

router = APIRouter(prefix="/usage", tags=["Resource Metering & Usage"])


@router.get("/ping")
def ping():
    return {"module": "usage", "status": "ready"}


@router.get(
    "",
    response_model=UsageResponse,
    status_code=status.HTTP_200_OK,
    summary="Xem mức sử dụng dung lượng và hạn mức hiện tại (FR-21, FR-24)"
)
def get_usage(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    q = get_quota_status(user=current_user, db=db)
    return UsageResponse(
        plan_name=q["plan_name"],
        storage_bytes_used=q["used_bytes"],
        storage_quota_bytes=q["quota_bytes"],
        storage_max_bytes=q["max_bytes"],
        storage_overage_bytes=q["overage_bytes"],
        storage_remaining_bytes=q["remaining_bytes"],
        percent_used=q["percent_used"],
        can_overage=q["can_overage"],
    )
