import uuid
from datetime import datetime
from typing import Literal, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.identity import User
from app.models.storage import FileItem
from app.schemas.file import (
    UploadUrlRequest,
    UploadUrlResponse,
    ConfirmUploadResponse,
    FileItemOut,
    FileListResponse,
    DownloadUrlResponse,
    ItemRenameRequest,
    ItemRenameResponse,
    ItemDeleteResponse,
)
from app.services.file_helpers import (
    check_duplicate_name,
    get_owned_folder,
    get_owned_item,
)
from app.services.quota import can_upload
from app.services.storage_service import (
    delete_s3_object,
    generate_presigned_download_url,
    generate_presigned_upload_url,
    head_s3_object,
)

router = APIRouter(prefix="/files", tags=["Files Management"])

@router.get("/ping")
def ping():
    return {"module": "files", "status": "ready"}

@router.get(
    "",
    response_model=FileListResponse,
    status_code=status.HTTP_200_OK,
    summary="Lấy danh sách tệp và thư mục đã hoàn tất (FR-10, FR-12)"
)
def list_files(
    parent_id: Optional[str] = Query(None, description="ID thư mục cha (mặc định root)"),
    page: int = Query(1, ge=1, description="Số trang"),
    limit: int = Query(50, ge=1, le=100, description="Số lượng mỗi trang"),
    sort_by: Literal["name", "size", "created_at"] = Query("created_at"),
    order: Literal["asc", "desc"] = Query("desc"),
    search: Optional[str] = Query(None, description="Tìm kiếm theo tên tệp"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(FileItem).filter(
        FileItem.user_id == current_user.id,
        FileItem.deleted_at.is_(None),
        FileItem.status == "completed",
    )

    if parent_id is None:
        query = query.filter(FileItem.parent_id.is_(None))
    else:
        get_owned_folder(db=db, user_id=current_user.id, folder_id=parent_id)
        query = query.filter(FileItem.parent_id == parent_id)

    if search:
        query = query.filter(FileItem.name.ilike(f"%{search.strip()}%"))

    sort_columns = {
        "name": FileItem.name,
        "size": func.coalesce(FileItem.actual_size, FileItem.size),
        "created_at": FileItem.created_at,
    }
    sort_col = sort_columns[sort_by]
    query = query.order_by(sort_col.asc() if order == "asc" else sort_col.desc())

    total = query.count()
    rows = query.offset((page - 1) * limit).limit(limit).all()

    items = [
        FileItemOut(
            id=row.id,
            name=row.name,
            is_folder=row.is_folder,
            size=int(row.actual_size if row.actual_size is not None else row.size),
            content_type=row.content_type,
            created_at=row.created_at,
        )
        for row in rows
    ]

    return FileListResponse(
        items=items,
        total=total,
        page=page,
        limit=limit,
    )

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

    # 5. Lưu metadata tệp vào PostgreSQL với trạng thái pending
    new_file = FileItem(
        id=file_id,
        user_id=current_user.id,
        parent_id=data.parent_id,
        name=data.name,
        is_folder=False,
        size=data.size,
        status="pending",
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

@router.post(
    "/{file_id}/confirm",
    response_model=ConfirmUploadResponse,
    status_code=status.HTTP_200_OK,
    summary="Xác nhận tệp đã upload lên MinIO và kiểm tra lại quota thực tế"
)
def confirm_upload(
    file_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # 1. Tìm FileItem thuộc quyền sở hữu của current_user (404 nếu không thấy hoặc không sở hữu)
    file_item = (
        db.query(FileItem)
        .filter(
            FileItem.id == file_id,
            FileItem.user_id == current_user.id,
            FileItem.is_folder.is_(False),
            FileItem.deleted_at.is_(None),
        )
        .first()
    )
    if not file_item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tệp."
        )

    # 2. Nếu đã xác nhận trước đó -> 200 OK (idempotent)
    if file_item.status == "completed":
        confirmed_size = int(
            file_item.actual_size if file_item.actual_size is not None else file_item.size
        )
        return ConfirmUploadResponse(
            message="Tệp đã được xác nhận trước đó.",
            file_id=file_item.id,
            size=confirmed_size,
            status=file_item.status,
        )

    # 3. Kiểm tra object thực tế trên MinIO bằng head_object; chưa có trên storage -> 409 Conflict
    try:
        actual_size = head_s3_object(file_item.object_key)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Tệp chưa được tải lên hệ thống lưu trữ. Vui lòng hoàn tất upload trước khi xác nhận.",
            )
        raise exc
    file_item.actual_size = actual_size

    # 4. Kiểm tra lại quota với dung lượng THỰC TẾ qua cùng hàm can_upload (loại trừ chính file đang pending)
    try:
        can_upload(
            user=current_user,
            size=actual_size,
            db=db,
            exclude_file_id=file_item.id,
        )
    except HTTPException as exc:
        if exc.status_code == status.HTTP_403_FORBIDDEN:
            # Vượt giới hạn thực tế -> Xóa ngay object trên MinIO và xóa bản ghi DB
            try:
                delete_s3_object(file_item.object_key)
            finally:
                db.delete(file_item)
                db.commit()
        raise exc

    # 5. Hợp lệ -> Chốt trạng thái completed và lưu actual_size
    file_item.status = "completed"
    db.commit()
    db.refresh(file_item)

    return ConfirmUploadResponse(
        message="Tệp đã được xác nhận thành công.",
        file_id=file_item.id,
        size=actual_size,
        status=file_item.status,
    )

@router.get(
    "/{file_id}/download-url",
    response_model=DownloadUrlResponse,
    status_code=status.HTTP_200_OK,
    summary="Cấp Presigned GET URL để tải tệp xuống (FR-09)"
)
def request_download_url(
    file_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    file_item = (
        db.query(FileItem)
        .filter(
            FileItem.id == file_id,
            FileItem.user_id == current_user.id,
            FileItem.is_folder.is_(False),
            FileItem.deleted_at.is_(None),
        )
        .first()
    )
    if not file_item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tệp."
        )

    if file_item.status != "completed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Tệp chưa hoàn tất tải lên hoặc chưa được xác nhận."
        )

    expires_in = 900  # 15 phút
    download_url = generate_presigned_download_url(
        object_key=file_item.object_key,
        expires_in=expires_in,
    )

    return DownloadUrlResponse(
        download_url=download_url,
        expires_in=expires_in,
    )


@router.patch(
    "/{file_id}",
    response_model=ItemRenameResponse,
    status_code=status.HTTP_200_OK,
    summary="Đổi tên tệp hoặc thư mục (FR-11)"
)
def rename_item(
    file_id: str,
    data: ItemRenameRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    item = get_owned_item(db=db, user_id=current_user.id, item_id=file_id)

    # File đang pending không được phép đổi tên
    if not item.is_folder and item.status != "completed":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tệp hoặc thư mục.",
        )

    conflict = check_duplicate_name(
        db=db,
        user_id=current_user.id,
        parent_id=item.parent_id,
        name=data.name,
        exclude_id=item.id,
    )
    if conflict is not None:
        return conflict

    item.name = data.name
    db.commit()
    db.refresh(item)

    return ItemRenameResponse(
        id=item.id,
        name=item.name,
        is_folder=item.is_folder,
        parent_id=item.parent_id,
    )


@router.delete(
    "/{file_id}",
    response_model=ItemDeleteResponse,
    status_code=status.HTTP_200_OK,
    summary="Xóa mềm tệp hoặc thư mục (đệ quy toàn bộ mục con, FR-11)"
)
def delete_item(
    file_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    MAX_FOLDER_DEPTH = 50
    item = get_owned_item(db=db, user_id=current_user.id, item_id=file_id)

    ids_to_delete = [item.id]
    if item.is_folder:
        frontier = [item.id]
        depth = 0
        while frontier and depth < MAX_FOLDER_DEPTH:
            children = (
                db.query(FileItem.id, FileItem.is_folder)
                .filter(
                    FileItem.user_id == current_user.id,
                    FileItem.parent_id.in_(frontier),
                    FileItem.deleted_at.is_(None),
                )
                .all()
            )
            if not children:
                break
            ids_to_delete.extend([c.id for c in children])
            frontier = [c.id for c in children if c.is_folder]
            depth += 1

    now = datetime.utcnow()
    try:
        deleted_count = (
            db.query(FileItem)
            .filter(
                FileItem.id.in_(ids_to_delete),
                FileItem.user_id == current_user.id,
                FileItem.deleted_at.is_(None),
            )
            .update({"deleted_at": now}, synchronize_session=False)
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Không thể xóa tệp hoặc thư mục: {str(exc)}",
        )

    # TODO: Orphan objects in MinIO will be cleaned up by a future background job.
    return ItemDeleteResponse(
        message="Xóa thành công.",
        deleted_count=deleted_count,
    )
