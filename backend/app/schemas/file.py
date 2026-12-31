from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field, field_validator


def _validate_item_name(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 255:
        raise ValueError("Tên tệp/thư mục phải từ 1 đến 255 ký tự.")
    if "/" in cleaned or "\\" in cleaned:
        raise ValueError("Tên tệp/thư mục không được chứa ký tự '/' hoặc '\\'.")
    if cleaned in (".", ".."):
        raise ValueError("Tên tệp/thư mục không được là '.' hoặc '..'.")
    return cleaned

class UploadUrlRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255, example="report.pdf")
    size: int = Field(..., gt=0, description="Kích thước tệp (bytes)", example=1048576)
    content_type: Optional[str] = Field(
        "application/octet-stream",
        max_length=100,
        example="application/pdf"
    )
    parent_id: Optional[str] = Field(None, example=None)

class UploadUrlResponse(BaseModel):
    upload_url: str
    file_id: str
    object_key: str
    expires_in: int = 900

class ConfirmUploadResponse(BaseModel):
    message: str
    file_id: str
    size: int
    status: str

class FileItemOut(BaseModel):
    id: str
    name: str
    is_folder: bool
    size: int
    content_type: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True

class FileListResponse(BaseModel):
    items: List[FileItemOut]
    total: int
    page: int
    limit: int

class DownloadUrlResponse(BaseModel):
    download_url: str
    expires_in: int = 900


class FolderCreateRequest(BaseModel):
    name: str = Field(..., example="Documents")
    parent_id: Optional[str] = Field(None, example=None)

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        return _validate_item_name(v)


class FolderCreateResponse(BaseModel):
    id: str
    name: str
    parent_id: Optional[str] = None
    is_folder: bool = True
    size: int = 0
    created_at: datetime

    class Config:
        from_attributes = True


class ItemRenameRequest(BaseModel):
    name: str = Field(..., example="NewName")

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        return _validate_item_name(v)


class ItemRenameResponse(BaseModel):
    id: str
    name: str
    is_folder: bool
    parent_id: Optional[str] = None

    class Config:
        from_attributes = True


class ItemDeleteResponse(BaseModel):
    message: str
    deleted_count: int
