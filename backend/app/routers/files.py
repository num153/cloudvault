import uuid
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.identity import User
from app.models.storage import FileItem
from app.schemas.file import UploadUrlRequest, UploadUrlResponse
from app.services.storage_service import can_upload, generate_presigned_upload_url

router = APIRouter(prefix="/files", tags=["Files Management"])

@router.get("/ping")
def ping():
    return {"module": "files", "status": "ready"}

@router.post(
    "/upload-url",
    response_model=UploadUrlResponse,
    status_code=status.HTTP_200_OK,
    summary="Kiểm tra quota và cấp Presigned URL để upload tệp (FR-08, FR-20)"
)
def request_upload_url(
    data: UploadUrlRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # 1. Kiểm tra dung lượng quota TRƯỚC KHI tạo URL (ném 403 nếu vượt mức)
    can_upload(user=current_user, size=data.size, db=db)

    # 2. Nếu có parent_id, kiểm tra thư mục cha hợp lệ và thuộc quyền sở hữu của user
    if data.parent_id:
        parent_folder = (
            db.query(FileItem)
            .filter(
                FileItem.id == data.parent_id,
                FileItem.user_id == current_user.id,
                FileItem.is_folder.is_(True),
                FileItem.deleted_at.is_(None),
            )
            .first()
        )
        if not parent_folder:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Không tìm thấy thư mục cha."
            )

    # 3. Tạo metadata file và object_key cô lập theo prefix user_<id>/
    file_id = f"fil_{uuid.uuid4().hex[:12]}"
    object_key = f"{current_user.storage_prefix}{file_id}_{data.name}"
    expires_in = 900

    # 4. Sinh Presigned PUT URL
    upload_url = generate_presigned_upload_url(
        object_key=object_key,
        content_type=data.content_type,
        expires_in=expires_in,
    )

    # 5. Lưu metadata tệp vào PostgreSQL
    new_file = FileItem(
        id=file_id,
        user_id=current_user.id,
        parent_id=data.parent_id,
        name=data.name,
        is_folder=False,
        size=data.size,
        object_key=object_key,
        content_type=data.content_type,
        created_at=datetime.utcnow(),
    )
    db.add(new_file)
    db.commit()

    return UploadUrlResponse(
        upload_url=upload_url,
        file_id=file_id,
        object_key=object_key,
        expires_in=expires_in,
    )
