import logging
from datetime import datetime, timedelta
from typing import Optional
from fastapi import HTTPException, status
from sqlalchemy import func, and_, or_
from sqlalchemy.orm import Session
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.core.config import settings
from app.models.identity import User
from app.models.storage import FileItem
from app.models.billing import Plan, Subscription

logger = logging.getLogger(__name__)
BYTES_PER_GB = 1024 * 1024 * 1024  # 1 GiB = 1,073,741,824 bytes

def _get_s3_public_client():
    cfg = Config(signature_version="s3v4", s3={"addressing_style": "path"})
    return boto3.client(
        "s3",
        endpoint_url=settings.S3_PUBLIC_ENDPOINT,
        aws_access_key_id=settings.S3_ACCESS_KEY,
        aws_secret_access_key=settings.S3_SECRET_KEY,
        region_name=settings.S3_REGION,
        config=cfg,
    )

def _get_s3_internal_client():
    cfg = Config(signature_version="s3v4", s3={"addressing_style": "path"})
    return boto3.client(
        "s3",
        endpoint_url=settings.S3_INTERNAL_ENDPOINT,
        aws_access_key_id=settings.S3_ACCESS_KEY,
        aws_secret_access_key=settings.S3_SECRET_KEY,
        region_name=settings.S3_REGION,
        config=cfg,
    )

def get_used_storage(
    db: Session,
    user_id: str,
    exclude_file_id: Optional[str] = None,
) -> int:
    """
    Tính tổng dung lượng đã sử dụng (bytes) của người dùng từ PostgreSQL:
    - Tổng actual_size (fallback về size nếu actual_size NULL) của các file status='completed'.
    - CỘNG thêm size của các file status='pending' được tạo trong vòng 1 giờ gần nhất
      (chống spam giữ chỗ vĩnh viễn nhưng vẫn ngăn spam xin URL vượt hạn mức).
    """
    one_hour_ago = datetime.utcnow() - timedelta(hours=1)

    completed_filter = FileItem.status == "completed"
    pending_filter = and_(
        FileItem.status == "pending",
        FileItem.created_at >= one_hour_ago,
    )

    conditions = [
        FileItem.user_id == user_id,
        FileItem.is_folder.is_(False),
        FileItem.deleted_at.is_(None),
        or_(completed_filter, pending_filter),
    ]
    if exclude_file_id:
        conditions.append(FileItem.id != exclude_file_id)

    effective_size = func.coalesce(FileItem.actual_size, FileItem.size)
    total_bytes = (
        db.query(func.coalesce(func.sum(effective_size), 0))
        .filter(*conditions)
        .scalar()
    )
    return int(total_bytes or 0)

def get_user_active_plan(db: Session, user_id: str) -> Plan:
    """
    Lấy gói dịch vụ đang hoạt động của người dùng qua Subscription.
    Gói đã bị vô hiệu hóa (is_active=False) vẫn giữ nguyên quyền lợi cho người đang đăng ký;
    chỉ fallback về gói Free khi người dùng hoàn toàn không có subscription nào đang active.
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

    if active_sub and active_sub.plan:
        return active_sub.plan

    logger.warning(
        "User %s has no active subscription; falling back to Free plan.",
        user_id,
    )
    free_plan = db.query(Plan).filter(Plan.id == "free").first()
    if free_plan:
        return free_plan

    # Fallback an toàn nếu DB chưa seed bảng plans
    return Plan(id="free", name="Free", quota_gb=1, price_per_extra_gb=0, is_active=True)

def can_upload(
    user: User,
    size: int,
    db: Session,
    exclude_file_id: Optional[str] = None,
) -> bool:
    """
    Re-export từ app.services.quota để tương thích ngược với các module đang import từ storage_service.
    """
    from app.services.quota import can_upload as _quota_can_upload

    return _quota_can_upload(user=user, size=size, db=db, exclude_file_id=exclude_file_id)

def generate_presigned_upload_url(
    object_key: str,
    content_type: Optional[str] = None,
    expires_in: int = 900,
) -> str:
    """
    Sinh Presigned PUT URL dùng S3_PUBLIC_ENDPOINT để trình duyệt tải file trực tiếp lên MinIO qua Nginx.
    """
    signer = _get_s3_public_client()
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

def generate_presigned_download_url(
    object_key: str,
    expires_in: int = 900,
) -> str:
    """
    Sinh Presigned GET URL dùng S3_PUBLIC_ENDPOINT (hết hạn sau 15 phút = 900s).
    """
    signer = _get_s3_public_client()
    return signer.generate_presigned_url(
        "get_object",
        Params={
            "Bucket": settings.S3_BUCKET_NAME,
            "Key": object_key,
        },
        ExpiresIn=expires_in,
    )

def head_s3_object(object_key: str) -> int:
    """
    Kiểm tra object tồn tại trên MinIO qua endpoint nội bộ và trả về ContentLength thực tế (bytes).
    Nếu không tồn tại -> ném HTTP 404.
    """
    s3 = _get_s3_internal_client()
    try:
        head = s3.head_object(Bucket=settings.S3_BUCKET_NAME, Key=object_key)
        return int(head["ContentLength"])
    except ClientError as exc:
        error_code = str(exc.response.get("Error", {}).get("Code", ""))
        if error_code in ("404", "NoSuchKey", "NotFound"):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Không tìm thấy tệp trên hệ thống lưu trữ. Vui lòng tải lên lại.",
            )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Lỗi khi kiểm tra tệp trên storage: {error_code}",
        )

def delete_s3_object(object_key: str) -> None:
    """
    Xóa object khỏi MinIO qua endpoint nội bộ (dùng khi hủy upload vượt quota).
    """
    s3 = _get_s3_internal_client()
    s3.delete_object(Bucket=settings.S3_BUCKET_NAME, Key=object_key)
