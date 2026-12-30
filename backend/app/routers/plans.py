from typing import List
from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.billing import Plan
from app.schemas.plan import PlanOut

router = APIRouter(prefix="/plans", tags=["Service Plans"])


@router.get("/ping")
def ping():
    return {"module": "plans", "status": "ready"}


@router.get(
    "",
    response_model=List[PlanOut],
    status_code=status.HTTP_200_OK,
    summary="Lấy danh sách các gói dịch vụ đang hoạt động (FR-19)"
)
def list_plans(db: Session = Depends(get_db)):
    plans = (
        db.query(Plan)
        .filter(Plan.is_active.is_(True))
        .order_by(Plan.quota_gb.asc())
        .all()
    )

    result: List[PlanOut] = []
    for plan in plans:
        can_overage = float(plan.price_per_extra_gb or 0) > 0
        quota_gb = int(plan.quota_gb)
        max_quota_gb = quota_gb * settings.OVERAGE_MAX_RATIO if can_overage else quota_gb
        result.append(
            PlanOut(
                id=plan.id,
                name=plan.name,
                quota_gb=quota_gb,
                max_quota_gb=max_quota_gb,
                price_month=int(plan.price_month or 0),
                price_per_extra_gb=int(plan.price_per_extra_gb or 0),
                can_overage=can_overage,
                is_active=bool(plan.is_active),
            )
        )
    return result
