import asyncio
import logging
from datetime import datetime, timedelta
from typing import Optional
from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session
import boto3

from app.core.config import settings
from app.core.database import engine, Base, SessionLocal, get_db
import app.models  # load all models into Base

from app.routers.auth import router as auth_router
from app.routers.admin import router as admin_router
from app.routers.plans import router as plans_router
from app.routers.subscription import router as subscription_router
from app.routers.files import router as files_router
from app.routers.folders import router as folders_router
from app.routers.shares import router as shares_router
from app.routers.usage import router as usage_router
from app.routers.invoices import router as invoices_router
from app.routers.payments import router as payments_router

# Khởi tạo tables nếu chưa có (kết hợp với Alembic)
Base.metadata.create_all(bind=engine)

app = FastAPI(
    title=settings.PROJECT_NAME,
    description="Backend API cho hệ thống Cloud Data Storage (Điện toán đám mây)",
    version="1.0.0",
    docs_url="/docs",
    openapi_url="/openapi.json"
)

# Cấu hình CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Đăng ký các router nghiệp vụ
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(plans_router)
app.include_router(subscription_router)
app.include_router(files_router)
app.include_router(folders_router)
app.include_router(shares_router)
app.include_router(usage_router)
app.include_router(invoices_router)
app.include_router(payments_router)

logger = logging.getLogger(__name__)
_usage_scheduler_task: Optional[asyncio.Task] = None


async def _daily_usage_scheduler_loop() -> None:
    """
    Vòng lặp nền đơn giản chạy lúc 00:05 UTC hằng ngày để chốt bảng usage_daily.
    """
    from app.services.metering import snapshot_daily_usage

    while True:
        now = datetime.utcnow()
        next_run = (now + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
        sleep_seconds = max(60.0, (next_run - now).total_seconds())
        await asyncio.sleep(sleep_seconds)

        db = SessionLocal()
        try:
            snapshot_daily_usage(db=db)
        except Exception as exc:
            db.rollback()
            logger.error("[Metering Scheduler Error] %s", exc)
        finally:
            db.close()


@app.on_event("startup")
async def on_startup():
    global _usage_scheduler_task
    # Tự động seed dữ liệu mẫu (3 gói dịch vụ & admin) nếu chưa có
    try:
        from seed import seed
        seed()
    except Exception as e:
        print(f"[Startup Seed Warning] {e}")

    if _usage_scheduler_task is None or _usage_scheduler_task.done():
        _usage_scheduler_task = asyncio.create_task(_daily_usage_scheduler_loop())


@app.on_event("shutdown")
async def on_shutdown():
    global _usage_scheduler_task
    if _usage_scheduler_task and not _usage_scheduler_task.done():
        _usage_scheduler_task.cancel()
        try:
            await _usage_scheduler_task
        except asyncio.CancelledError:
            pass

@app.get("/")
def read_root():
    return {
        "status": "online",
        "service": settings.PROJECT_NAME,
        "version": "1.0.0",
        "message": "Backend FastAPI đã sẵn sàng kết nối!"
    }

@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    health_status = {
        "api": "healthy",
        "database": "unknown",
        "minio_storage": "unknown"
    }

    # Kiểm tra PostgreSQL
    try:
        db.execute(text("SELECT 1"))
        health_status["database"] = "connected"
    except Exception as e:
        health_status["database"] = f"error: {str(e)}"

    # Kiểm tra MinIO (nội bộ)
    try:
        s3_client = boto3.client(
            "s3",
            endpoint_url=settings.S3_INTERNAL_ENDPOINT,
            aws_access_key_id=settings.S3_ACCESS_KEY,
            aws_secret_access_key=settings.S3_SECRET_KEY,
            region_name=settings.S3_REGION
        )
        response = s3_client.list_buckets()
        buckets = [b["Name"] for b in response.get("Buckets", [])]
        health_status["minio_storage"] = {
            "status": "connected",
            "buckets": buckets
        }
    except Exception as e:
        health_status["minio_storage"] = f"error: {str(e)}"

    return health_status
