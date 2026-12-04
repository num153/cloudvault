from typing import Optional
from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session
import boto3
from botocore.config import Config

from app.core.config import settings
from app.models.identity import User
from app.models.storage import FileItem
from app.models.billing import Plan, Subscription

BYTES_PER_GB = 1024 * 1024 * 1024  # 1 GiB = 1,073,741,824 bytes

def get_used_storage(db: Session, user_id: str) -> int:
    """
    Tính tổng dung lượng đã sử dụng (bytes) của người dùng từ PostgreSQL:
    Chỉ cộng các file đang hoạt động (is_folder=False, deleted_at IS NULL).
    """
    total_bytes = (
        db.query(func.coalesce(func.sum(FileItem.size), 0))
        .filter(
            FileItem.user_id == user_id,
            FileItem.is_folder.is_(False),
            FileItem.deleted_at.is_(None),
        )
        .scalar()
    )
    return int(total_bytes or 0)

def get_user_active_plan(db: Session, user_id: str) -> Plan:
    """
    Lấy gói dịch vụ đang hoạt động của người dùng qua Subscription.
    Nếu không có subscription đang active, mặc định dùng gói Free.
    """
    active_sub = (
        db.query(Subscription)
        .filter(
            Subscription.user_id == user_id,
            Subscription.status == "active",
        )
        .order_by(Subscription.start_date.desc())
        .first()
    )

    if active_sub and active_sub.plan and active_sub.plan.is_active:
        return active_sub.plan

    free_plan = db.query(Plan).filter(Plan.id == "free").first()
    if free_plan:
        return free_plan

    # Fallback an toàn nếu DB chưa seed bảng plans
    return Plan(id="free", name="Free", quota_gb=1, is_active=True)

def can_upload(user: User, size: int, db: Session) -> bool:
    """
    Kiểm tra người dùng có đủ dung lượng quota để tải lên tệp kích thước `size` (bytes) hay không.
    - Nếu vượt quá giới hạn gói -> ném HTTP 403 Forbidden.
    - Nếu hợp lệ -> trả về True.
    """
    if size < 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Kích thước tệp không hợp lệ.",
        )

    current_usage = get_used_storage(db=db, user_id=user.id)
    plan = get_user_active_plan(db=db, user_id=user.id)
    storage_limit = int(plan.quota_gb) * BYTES_PER_GB
    potential_usage = current_usage + size

    if potential_usage > storage_limit:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Storage quota exceeded. "
                f"Used: {current_usage} bytes, Requested: {size} bytes, "
                f"Limit ({plan.name}): {storage_limit} bytes. Please upgrade your plan."
            ),
        )

    return True

def generate_presigned_upload_url(
    object_key: str,
    content_type: Optional[str] = None,
    expires_in: int = 900,
) -> str:
    """
    Sinh Presigned PUT URL dùng S3_PUBLIC_ENDPOINT để trình duyệt tải file trực tiếp lên MinIO qua Nginx.
    """
    cfg = Config(signature_version="s3v4", s3={"addressing_style": "path"})
    signer = boto3.client(
        "s3",
        endpoint_url=settings.S3_PUBLIC_ENDPOINT,
        aws_access_key_id=settings.S3_ACCESS_KEY,
        aws_secret_access_key=settings.S3_SECRET_KEY,
        region_name=settings.S3_REGION,
        config=cfg,
    )
    params = {
        "Bucket": settings.S3_BUCKET_NAME,
        "Key": object_key,
    }
    if content_type:
        params["ContentType"] = content_type

    return signer.generate_presigned_url(
        "put_object",
        Params=params,
        ExpiresIn=expires_in,
    )
