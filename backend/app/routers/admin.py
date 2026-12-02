from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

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
)

router = APIRouter(prefix="/admin", tags=["Admin Management"])

@router.get("/ping")
def ping(current_admin: User = Depends(require_admin)):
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
    current_admin: User = Depends(require_admin),
):
    query = db.query(User)
    if search:
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(User.email.ilike(pattern), User.full_name.ilike(pattern))
        )

    total = query.count()
    items = (
        query.order_by(User.created_at.desc())
        .offset((page - 1) * limit)
        .limit(limit)
        .all()
    )

    return AdminUserListResponse(
        items=items,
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

    if data.status is not None:
        user.status = data.status
    if data.role is not None:
        user.role = data.role

    db.commit()
    db.refresh(user)
    return user

# ------------------------------------------------------------------
# 2. Thống kê tổng quan (Stats)
# ------------------------------------------------------------------
@router.get(
    "/stats",
    response_model=AdminStatsResponse,
    summary="Dashboard thống kê tổng quan hệ thống (FR-37)"
)
def get_stats(
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_admin),
):
    total_users = db.query(func.count(User.id)).scalar() or 0
    active_users = (
        db.query(func.count(User.id))
        .filter(User.status == "active")
        .scalar()
        or 0
    )
    total_files = (
        db.query(func.count(FileItem.id))
        .filter(FileItem.is_folder.is_(False), FileItem.deleted_at.is_(None))
        .scalar()
        or 0
    )
    total_storage_bytes = (
        db.query(func.coalesce(func.sum(FileItem.size), 0))
        .filter(FileItem.is_folder.is_(False), FileItem.deleted_at.is_(None))
        .scalar()
        or 0
    )
    total_revenue = float(
        db.query(func.coalesce(func.sum(Invoice.amount), 0))
        .filter(Invoice.status == "PAID")
        .scalar()
        or 0
    )

    return AdminStatsResponse(
        total_users=total_users,
        active_users=active_users,
        total_files=total_files,
        total_storage_bytes=total_storage_bytes,
        total_revenue=total_revenue,
    )

# ------------------------------------------------------------------
# 3. Quản lý gói dịch vụ (CRUD /admin/plans)
# ------------------------------------------------------------------
@router.get(
    "/plans",
    response_model=List[AdminPlanOut],
    summary="Danh sách tất cả gói dịch vụ (FR-36)"
)
def list_plans(
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_admin),
):
    return db.query(Plan).all()

@router.post(
    "/plans",
    response_model=AdminPlanOut,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo gói dịch vụ mới (FR-36)"
)
def create_plan(
    data: AdminPlanCreateRequest,
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_admin),
):
    existing = db.query(Plan).filter(Plan.id == data.id).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mã gói dịch vụ đã tồn tại."
        )

    plan = Plan(**data.model_dump())
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan

@router.patch(
    "/plans/{plan_id}",
    response_model=AdminPlanOut,
    summary="Cập nhật thông tin gói dịch vụ (FR-36)"
)
def update_plan(
    plan_id: str,
    data: AdminPlanUpdateRequest,
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_admin),
):
    plan = db.query(Plan).filter(Plan.id == plan_id).first()
    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy gói dịch vụ."
        )

    update_data = data.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(plan, field, value)

    db.commit()
    db.refresh(plan)
    return plan

@router.delete(
    "/plans/{plan_id}",
    summary="Vô hiệu hóa hoặc xóa gói dịch vụ (FR-36)"
)
def delete_plan(
    plan_id: str,
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_admin),
):
    plan = db.query(Plan).filter(Plan.id == plan_id).first()
    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy gói dịch vụ."
        )

    in_use = db.query(Subscription).filter(Subscription.plan_id == plan_id).first()
    if in_use:
        plan.is_active = False
        db.commit()
        return {"message": f"Gói '{plan.name}' đang có người sử dụng nên đã được chuyển sang trạng thái vô hiệu hóa."}

    db.delete(plan)
    db.commit()
    return {"message": f"Đã xóa gói dịch vụ '{plan.name}'."}
