from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field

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
