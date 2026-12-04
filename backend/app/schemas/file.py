from typing import Optional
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
