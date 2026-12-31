from typing import Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.deps import require_admin
from app.models.identity import User
from app.models.storage import FileItem
from app.models.billing import Plan, Subscription, Invoice
from app.schemas.admin import (
    AdminUserOut,
    AdminUserListResponse,
    AdminUserUpdateRequest,
    AdminStatsResponse,
    AdminPlanOut,
    AdminPlanCreateRequest,
    AdminPlanUpdateRequest,
    AdminPlanDeleteResponse,
)

PROTECTED_PLAN_IDS = {"free"}

router = APIRouter(
    prefix="/admin",
    tags=["Admin Management"],
    dependencies=[Depends(require_admin)],
)


def _build_admin_user_outs(db: Session, users: List[User]) -> List[AdminUserOut]:
    if not users:
        return []

    user_ids = [u.id for u in users]

    # Grouped query: gói đang active của các user trên trang hiện tại
    sub_rows = (
        db.query(Subscription.user_id, Plan.name)
        .join(Plan, Subscription.plan_id == Plan.id)
        .filter(
            Subscription.user_id.in_(user_ids),
            Subscription.status == "active",
        )
        .order_by(Subscription.start_date.desc())
        .all()
    )
    plan_by_user: Dict[str, str] = {}
    for uid, pname in sub_rows:
        if uid not in plan_by_user:
            plan_by_user[uid] = pname

    # Grouped query: tổng dung lượng đã dùng (completed, không phải folder, chưa xóa)
    effective_size = func.coalesce(FileItem.actual_size, FileItem.size)
    usage_rows = (
        db.query(FileItem.user_id, func.coalesce(func.sum(effective_size), 0))
        .filter(
            FileItem.user_id.in_(user_ids),
            FileItem.is_folder.is_(False),
            FileItem.deleted_at.is_(None),
            FileItem.status == "completed",
        )
        .group_by(FileItem.user_id)
        .all()
    )
    usage_by_user: Dict[str, int] = {uid: int(total or 0) for uid, total in usage_rows}

    return [
        AdminUserOut(
            id=u.id,
            email=u.email,
            full_name=u.full_name,
            role=u.role,
            status=u.status,
            created_at=u.created_at,
            plan_name=plan_by_user.get(u.id),
            storage_bytes_used=usage_by_user.get(u.id, 0),
        )
        for u in users
    ]


def _build_admin_plan_out(plan: Plan, active_subscribers: int) -> AdminPlanOut:
    """
    Chuyển đổi model Plan sang AdminPlanOut.
    Lưu ý: price_per_extra_gb == 0 nghĩa là gói không cho phép vượt quota (can_overage = False).
    """
    price_extra = int(plan.price_per_extra_gb or 0)
    can_overage = price_extra > 0
    quota_gb = int(plan.quota_gb)
    max_quota_gb = quota_gb * settings.OVERAGE_MAX_RATIO if can_overage else quota_gb
    return AdminPlanOut(
        id=plan.id,
        name=plan.name,
        quota_gb=quota_gb,
        max_quota_gb=max_quota_gb,
        price_month=int(plan.price_month or 0),
        price_per_extra_gb=price_extra,
        can_overage=can_overage,
        is_active=bool(plan.is_active),
        active_subscribers=active_subscribers,
    )


@router.get("/ping")
def ping():
    return {"module": "admin", "status": "ready"}


# ------------------------------------------------------------------
# 1. Quản lý người dùng (Users)
# ------------------------------------------------------------------
@router.get(
    "/users",
    response_model=AdminUserListResponse,
    summary="Lấy danh sách người dùng có phân trang (FR-35)"
)
def list_users(
    page: int = Query(1, ge=1, description="Số trang"),
    limit: int = Query(20, ge=1, le=100, description="Số lượng mỗi trang"),
    search: Optional[str] = Query(None, description="Tìm kiếm theo email hoặc họ tên"),
    db: Session = Depends(get_db),
):
    query = db.query(User)
    if search:
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(User.email.ilike(pattern), User.full_name.ilike(pattern))
        )

    total = query.count()
    users = (
        query.order_by(User.created_at.desc())
        .offset((page - 1) * limit)
        .limit(limit)
        .all()
    )

    return AdminUserListResponse(
        items=_build_admin_user_outs(db=db, users=users),
        total=total,
        page=page,
        limit=limit,
    )


@router.patch(
    "/users/{user_id}",
    response_model=AdminUserOut,
    summary="Cập nhật trạng thái hoặc vai trò người dùng (FR-35)"
)
def update_user(
    user_id: str,
    data: AdminUserUpdateRequest,
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_admin),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy người dùng."
        )

    changing_status = data.status is not None and data.status != user.status
    changing_role = data.role is not None and data.role != user.role

    if user.id == current_admin.id and (changing_status or changing_role):
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "detail": "Không thể tự thay đổi trạng thái hoặc vai trò của chính mình.",
                "code": "SELF_MODIFICATION_NOT_ALLOWED",
            },
        )

    if user.role == "admin" and user.status == "active":
        demoting_or_locking = (
            (data.status is not None and data.status != "active")
            or (data.role is not None and data.role != "admin")
        )
        if demoting_or_locking:
            active_admin_count = (
                db.query(func.count(User.id))
                .filter(User.role == "admin", User.status == "active")
                .scalar()
                or 0
            )
            if active_admin_count <= 1:
                return JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content={
                        "detail": "Không thể khóa hoặc hạ quyền quản trị viên hoạt động cuối cùng.",
                        "code": "LAST_ADMIN",
                    },
                )

    if data.status is not None:
        user.status = data.status
    if data.role is not None:
        user.role = data.role

    db.commit()
    db.refresh(user)
    return _build_admin_user_outs(db=db, users=[user])[0]


# ------------------------------------------------------------------
# 2. Thống kê tổng quan (Stats)
# ------------------------------------------------------------------
@router.get(
    "/stats",
    response_model=AdminStatsResponse,
    summary="Dashboard thống kê tổng quan hệ thống (FR-37)"
)
def get_stats(db: Session = Depends(get_db)):
    total_users = db.query(func.count(User.id)).scalar() or 0
    active_users = (
        db.query(func.count(User.id))
        .filter(User.status == "active")
        .scalar()
        or 0
    )

    completed_file_filters = (
        FileItem.is_folder.is_(False),
        FileItem.deleted_at.is_(None),
        FileItem.status == "completed",
    )
    total_files = (
        db.query(func.count(FileItem.id))
        .filter(*completed_file_filters)
        .scalar()
        or 0
    )
    effective_size = func.coalesce(FileItem.actual_size, FileItem.size)
    total_storage_bytes = int(
        db.query(func.coalesce(func.sum(effective_size), 0))
        .filter(*completed_file_filters)
        .scalar()
        or 0
    )
    total_revenue = float(
        db.query(func.coalesce(func.sum(Invoice.amount), 0))
        .filter(func.lower(Invoice.status) == "paid")
        .scalar()
        or 0
    )
    expected_monthly_revenue = int(
        db.query(func.coalesce(func.sum(Plan.price_month), 0))
        .join(Subscription, Subscription.plan_id == Plan.id)
        .filter(Subscription.status == "active")
        .scalar()
        or 0
    )
    plan_count_rows = (
        db.query(Plan.name, func.count(Subscription.id))
        .join(Subscription, Subscription.plan_id == Plan.id)
        .filter(Subscription.status == "active")
        .group_by(Plan.name)
        .all()
    )
    users_by_plan = {pname: int(cnt) for pname, cnt in plan_count_rows}

    return AdminStatsResponse(
        total_users=total_users,
        active_users=active_users,
        total_files=total_files,
        total_storage_bytes=total_storage_bytes,
        total_revenue=total_revenue,
        expected_monthly_revenue=expected_monthly_revenue,
        users_by_plan=users_by_plan,
    )


# ------------------------------------------------------------------
# 3. Quản lý gói dịch vụ (CRUD /admin/plans)
# ------------------------------------------------------------------
@router.get(
    "/plans",
    response_model=List[AdminPlanOut],
    summary="Danh sách tất cả gói dịch vụ (FR-36)"
)
def list_plans(db: Session = Depends(get_db)):
    plans = db.query(Plan).order_by(Plan.quota_gb.asc()).all()
    sub_counts_rows = (
        db.query(Subscription.plan_id, func.count(Subscription.id))
        .filter(Subscription.status == "active")
        .group_by(Subscription.plan_id)
        .all()
    )
    sub_counts = {pid: int(cnt) for pid, cnt in sub_counts_rows}
    return [_build_admin_plan_out(p, sub_counts.get(p.id, 0)) for p in plans]


@router.post(
    "/plans",
    response_model=AdminPlanOut,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo gói dịch vụ mới (FR-36)"
)
def create_plan(
    data: AdminPlanCreateRequest,
    db: Session = Depends(get_db),
):
    existing_id = db.query(Plan).filter(Plan.id == data.id).first()
    if existing_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mã gói dịch vụ đã tồn tại."
        )

    existing_name = (
        db.query(Plan)
        .filter(func.lower(Plan.name) == data.name.lower())
        .first()
    )
    if existing_name:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": f"Tên gói '{data.name}' đã tồn tại.",
                "code": "NAME_EXISTS",
            },
        )

    plan = Plan(
        id=data.id,
        name=data.name,
        quota_gb=data.quota_gb,
        price_month=data.price_month,
        price_per_extra_gb=data.price_per_extra_gb,
        price_per_egress_gb=0,
        is_active=data.is_active,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return _build_admin_plan_out(plan, 0)


@router.patch(
    "/plans/{plan_id}",
    response_model=AdminPlanOut,
    summary="Cập nhật thông tin gói dịch vụ (FR-36)"
)
def update_plan(
    plan_id: str,
    data: AdminPlanUpdateRequest,
    db: Session = Depends(get_db),
):
    plan = db.query(Plan).filter(Plan.id == plan_id).first()
    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy gói dịch vụ."
        )

    if plan.id in PROTECTED_PLAN_IDS:
        if data.is_active is False:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "detail": f"Không thể vô hiệu hóa gói mặc định '{plan.id}'.",
                    "code": "PLAN_PROTECTED",
                },
            )
        if (data.price_month is not None and data.price_month != 0) or (
            data.price_per_extra_gb is not None and data.price_per_extra_gb != 0
        ):
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "detail": f"Gói mặc định '{plan.id}' phải giữ giá tháng và phí vượt bằng 0.",
                    "code": "PLAN_PROTECTED",
                },
            )

    if data.name is not None:
        duplicate_name = (
            db.query(Plan)
            .filter(func.lower(Plan.name) == data.name.lower(), Plan.id != plan.id)
            .first()
        )
        if duplicate_name:
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={
                    "detail": f"Tên gói '{data.name}' đã tồn tại.",
                    "code": "NAME_EXISTS",
                },
            )

    update_data = data.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(plan, field, value)

    db.commit()
    db.refresh(plan)
    active_subscribers = (
        db.query(func.count(Subscription.id))
        .filter(Subscription.plan_id == plan.id, Subscription.status == "active")
        .scalar()
        or 0
    )
    return _build_admin_plan_out(plan, int(active_subscribers))


@router.delete(
    "/plans/{plan_id}",
    response_model=AdminPlanDeleteResponse,
    summary="Vô hiệu hóa hoặc xóa gói dịch vụ (FR-36)"
)
def delete_plan(
    plan_id: str,
    db: Session = Depends(get_db),
):
    plan = db.query(Plan).filter(Plan.id == plan_id).first()
    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy gói dịch vụ."
        )

    if plan.id in PROTECTED_PLAN_IDS:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "detail": f"Không thể vô hiệu hóa hoặc xóa gói mặc định '{plan.id}'.",
                "code": "PLAN_PROTECTED",
            },
        )

    in_use = db.query(Subscription).filter(Subscription.plan_id == plan_id).first()
    if in_use:
        plan.is_active = False
        db.commit()
        return AdminPlanDeleteResponse(
            message=f"Gói '{plan.name}' đang có người sử dụng nên đã được chuyển sang trạng thái vô hiệu hóa.",
            action="deactivated",
        )

    db.delete(plan)
    db.commit()
    return AdminPlanDeleteResponse(
        message=f"Đã xóa gói dịch vụ '{plan.name}'.",
        action="deleted",
    )
