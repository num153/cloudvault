import uuid
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.billing import Plan, Subscription
from app.models.identity import User
from app.schemas.plan import SubscriptionChangeRequest, SubscriptionOut
from app.services.quota import BYTES_PER_GB, get_active_plan, get_quota_status

router = APIRouter(prefix="/subscription", tags=["Subscriptions"])


@router.get(
    "",
    response_model=SubscriptionOut,
    status_code=status.HTTP_200_OK,
    summary="Xem gói dịch vụ đang đăng ký hiện tại"
)
def get_subscription(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    active_sub = (
        db.query(Subscription)
        .filter(
            Subscription.user_id == current_user.id,
            Subscription.status == "active",
        )
        .order_by(Subscription.start_date.desc())
        .first()
    )

    if active_sub and active_sub.plan:
        return SubscriptionOut(
            plan_id=active_sub.plan.id,
            plan_name=active_sub.plan.name,
            status=active_sub.status,
            start_date=active_sub.start_date,
        )

    fallback_plan = get_active_plan(user=current_user, db=db)
    return SubscriptionOut(
        plan_id=fallback_plan.id,
        plan_name=fallback_plan.name,
        status="active",
        start_date=current_user.created_at,
    )


@router.post(
    "/change",
    response_model=SubscriptionOut,
    status_code=status.HTTP_200_OK,
    summary="Nâng cấp hoặc hạ cấp gói dịch vụ (có hiệu lực ngay lập tức, FR-22)"
)
def change_subscription(
    data: SubscriptionChangeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    target_plan = (
        db.query(Plan)
        .filter(Plan.id == data.plan_id, Plan.is_active.is_(True))
        .first()
    )
    if not target_plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Gói dịch vụ không tồn tại hoặc đã ngừng cung cấp.",
        )

    quota_info = get_quota_status(user=current_user, db=db)
    used_bytes = quota_info["used_bytes"]
    target_quota_bytes = int(target_plan.quota_gb) * BYTES_PER_GB

    try:
        # Khóa các bản ghi subscription đang active của user để chống race condition khi gọi đồng thời
        active_subs = (
            db.query(Subscription)
            .filter(
                Subscription.user_id == current_user.id,
                Subscription.status == "active",
            )
            .with_for_update()
            .all()
        )

        current_plan_id = active_subs[0].plan_id if active_subs else quota_info["plan_id"]
        if current_plan_id == target_plan.id:
            db.rollback()
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={
                    "detail": f"Bạn đang sử dụng gói {target_plan.name}.",
                    "code": "ALREADY_ON_PLAN",
                },
            )

        if used_bytes > target_quota_bytes:
            db.rollback()
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={
                    "detail": (
                        f"Không thể hạ cấp xuống gói {target_plan.name} vì dung lượng đang dùng "
                        f"({used_bytes} bytes) vượt quá hạn mức gói đích ({target_quota_bytes} bytes)."
                    ),
                    "code": "DOWNGRADE_NOT_ALLOWED",
                    "used_bytes": used_bytes,
                    "target_quota_bytes": target_quota_bytes,
                },
            )

        now = datetime.utcnow()
        for sub in active_subs:
            sub.status = "cancelled"
            sub.end_date = now

        new_sub = Subscription(
            id=f"sub_{uuid.uuid4().hex[:12]}",
            user_id=current_user.id,
            plan_id=target_plan.id,
            start_date=now,
            status="active",
        )
        db.add(new_sub)
        db.commit()
        db.refresh(new_sub)

        return SubscriptionOut(
            plan_id=target_plan.id,
            plan_name=target_plan.name,
            status=new_sub.status,
            start_date=new_sub.start_date,
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Không thể thay đổi gói dịch vụ: {str(exc)}",
        )
