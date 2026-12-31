import uuid
from datetime import datetime
from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.identity import User
from app.models.storage import FileItem
from app.schemas.file import FolderCreateRequest, FolderCreateResponse
from app.services.file_helpers import check_duplicate_name, get_owned_folder

router = APIRouter(prefix="/folders", tags=["Folders Management"])


@router.post(
    "",
    response_model=FolderCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo thư mục mới (FR-11)"
)
def create_folder(
    data: FolderCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if data.parent_id is not None:
        get_owned_folder(db=db, user_id=current_user.id, folder_id=data.parent_id)

    conflict = check_duplicate_name(
        db=db,
        user_id=current_user.id,
        parent_id=data.parent_id,
        name=data.name,
    )
    if conflict is not None:
        return conflict

    new_folder = FileItem(
        id=f"fil_{uuid.uuid4().hex[:12]}",
        user_id=current_user.id,
        parent_id=data.parent_id,
        name=data.name,
        is_folder=True,
        status="completed",
        size=0,
        actual_size=0,
        object_key=None,
        content_type=None,
        created_at=datetime.utcnow(),
    )
    db.add(new_folder)
    db.commit()
    db.refresh(new_folder)

    return FolderCreateResponse(
        id=new_folder.id,
        name=new_folder.name,
        parent_id=new_folder.parent_id,
        is_folder=True,
        size=0,
        created_at=new_folder.created_at,
    )
