from typing import Optional
from fastapi import HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.storage import FileItem


def get_owned_item(db: Session, user_id: str, item_id: str) -> FileItem:
    """
    Lấy FileItem (file hoặc folder) thuộc quyền sở hữu của user và chưa bị xóa mềm.
    Không tìm thấy, không thuộc sở hữu hoặc đã xóa -> 404 Not Found.
    """
    item = (
        db.query(FileItem)
        .filter(
            FileItem.id == item_id,
            FileItem.user_id == user_id,
            FileItem.deleted_at.is_(None),
        )
        .first()
    )
    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tệp hoặc thư mục.",
        )
    return item


def get_owned_folder(db: Session, user_id: str, folder_id: str) -> FileItem:
    """
    Lấy thư mục thuộc quyền sở hữu của user và chưa bị xóa mềm.
    """
    folder = (
        db.query(FileItem)
        .filter(
            FileItem.id == folder_id,
            FileItem.user_id == user_id,
            FileItem.is_folder.is_(True),
            FileItem.deleted_at.is_(None),
        )
        .first()
    )
    if not folder:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy thư mục.",
        )
    return folder


def check_duplicate_name(
    db: Session,
    user_id: str,
    parent_id: Optional[str],
    name: str,
    exclude_id: Optional[str] = None,
) -> Optional[JSONResponse]:
    """
    Kiểm tra trùng tên không phân biệt hoa thường trong cùng thư mục cha
    (file và thư mục dùng chung namespace, chỉ xét deleted_at IS NULL và status='completed').
    Nếu trùng -> trả về JSONResponse 409 với code 'NAME_EXISTS'.
    """
    query = db.query(FileItem).filter(
        FileItem.user_id == user_id,
        FileItem.deleted_at.is_(None),
        FileItem.status == "completed",
        func.lower(FileItem.name) == name.lower(),
    )
    if parent_id is None:
        query = query.filter(FileItem.parent_id.is_(None))
    else:
        query = query.filter(FileItem.parent_id == parent_id)

    if exclude_id:
        query = query.filter(FileItem.id != exclude_id)

    if query.first():
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": f"Tên '{name}' đã tồn tại trong thư mục này.",
                "code": "NAME_EXISTS",
            },
        )
    return None
