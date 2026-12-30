"""
Script khởi tạo dữ liệu mẫu (Seed Data):
- Luôn tạo 3 gói dịch vụ (Free, Basic, Pro) theo cơ chế create-if-not-exists (KHÔNG ghi đè).
- Tạo tài khoản Admin (kèm gói Free active) theo cấu hình ADMIN_EMAIL / ADMIN_PASSWORD.
- Chỉ tạo các tài khoản mock test khi SEED_MOCK_DATA=true (CHỈ DÙNG CHO LOCAL DEV).
"""
import logging
import uuid
from datetime import datetime
from typing import List, Optional, Tuple

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import get_password_hash
from app.models.billing import Plan, Subscription
from app.models.identity import User
from app.models.storage import FileItem

logger = logging.getLogger(__name__)

NEARFULL_FAKE_FILE_NAME = "fake-large-file.bin"
NEARFULL_FAKE_FILE_SIZE = 1020054732  # ~0.95 GB


def _new_user_id() -> str:
    return f"usr_{uuid.uuid4().hex[:12]}"


def _new_subscription_id() -> str:
    return f"sub_{uuid.uuid4().hex[:12]}"


def _new_file_id() -> str:
    return f"fil_{uuid.uuid4().hex[:12]}"


def _ensure_plans(db: Session) -> None:
    plans_data = [
        {
            "id": "free",
            "name": "Free",
            "quota_gb": 1,
            "price_month": 0,
            "price_per_extra_gb": 0,
            "price_per_egress_gb": 0,
            "is_active": True,
        },
        {
            "id": "basic",
            "name": "Basic",
            "quota_gb": 20,
            "price_month": 50000,
            "price_per_extra_gb": 3000,
            "price_per_egress_gb": 1000,
            "is_active": True,
        },
        {
            "id": "pro",
            "name": "Pro",
            "quota_gb": 100,
            "price_month": 200000,
            "price_per_extra_gb": 3000,
            "price_per_egress_gb": 1000,
            "is_active": True,
        },
    ]

    for p_data in plans_data:
        existing_plan = db.query(Plan).filter(Plan.id == p_data["id"]).first()
        if not existing_plan:
            db.add(Plan(**p_data))
            print(f"[Seed] Created Plan: {p_data['name']}")
        else:
            print(f"[Seed] Plan {p_data['name']} already exists (kept unchanged).")


def _get_or_create_user_with_subscription(
    db: Session,
    email: str,
    password: str,
    full_name: str,
    role: str,
    status: str,
    plan_id: str,
) -> User:
    """
    Tạo user mới (dùng cùng format ID và bcrypt helper như /auth/register) nếu chưa tồn tại,
    và đảm bảo user có đúng 1 subscription active.
    """
    user = db.query(User).filter(User.email == email).first()
    if not user:
        user = User(
            id=_new_user_id(),
            email=email,
            password_hash=get_password_hash(password),
            full_name=full_name,
            role=role,
            status=status,
            created_at=datetime.utcnow(),
        )
        db.add(user)
        db.flush()

    active_sub = (
        db.query(Subscription)
        .filter(
            Subscription.user_id == user.id,
            Subscription.status == "active",
        )
        .first()
    )
    if not active_sub:
        db.add(
            Subscription(
                id=_new_subscription_id(),
                user_id=user.id,
                plan_id=plan_id,
                start_date=datetime.utcnow(),
                status="active",
            )
        )
        db.flush()

    return user


def _ensure_nearfull_fake_file(db: Session, user: User) -> None:
    # NOTE: This row exists only for quota testing; downloading it will fail (no object in MinIO).
    existing_file = (
        db.query(FileItem)
        .filter(
            FileItem.user_id == user.id,
            FileItem.name == NEARFULL_FAKE_FILE_NAME,
            FileItem.deleted_at.is_(None),
        )
        .first()
    )
    if not existing_file:
        file_id = _new_file_id()
        db.add(
            FileItem(
                id=file_id,
                user_id=user.id,
                parent_id=None,
                name=NEARFULL_FAKE_FILE_NAME,
                is_folder=False,
                size=NEARFULL_FAKE_FILE_SIZE,
                actual_size=NEARFULL_FAKE_FILE_SIZE,
                status="completed",
                object_key=f"{user.storage_prefix}{file_id}_{NEARFULL_FAKE_FILE_NAME}",
                content_type="application/octet-stream",
                created_at=datetime.utcnow(),
            )
        )


def _log_account_summary(db: Session, emails: List[str]) -> None:
    print("\n[Seed] Tài khoản hiện có trong hệ thống:")
    print(f"{'Email':<25} | {'Role':<8} | {'Plan':<8} | {'Status':<10}")
    print("-" * 60)
    for email in emails:
        user = db.query(User).filter(User.email == email).first()
        if not user:
            continue
        active_sub = (
            db.query(Subscription)
            .filter(
                Subscription.user_id == user.id,
                Subscription.status == "active",
            )
            .order_by(Subscription.start_date.desc())
            .first()
        )
        plan_name = active_sub.plan.name if active_sub and active_sub.plan else "N/A"
        print(f"{user.email:<25} | {user.role:<8} | {plan_name:<8} | {user.status:<10}")

    if settings.SEED_MOCK_DATA:
        print(f"[Seed] Mật khẩu dùng chung cho mock users (dev only): {settings.SEED_MOCK_PASSWORD}")


def seed() -> None:
    db = SessionLocal()
    tracked_emails: List[str] = [settings.ADMIN_EMAIL]
    mock_specs: List[Tuple[str, str, str, str]] = [
        ("free@test.com", "Free User", "free", "active"),
        ("free2@test.com", "Free User 2", "free", "active"),
        ("basic@test.com", "Basic User", "basic", "active"),
        ("pro@test.com", "Pro User", "pro", "active"),
        ("nearfull@test.com", "Nearfull User", "free", "active"),
        ("locked@test.com", "Locked User", "free", "suspended"),
    ]
    tracked_emails.extend([spec[0] for spec in mock_specs])

    try:
        # 1. Luôn seed Plans (chỉ tạo nếu chưa có, không bao giờ ghi đè)
        _ensure_plans(db)
        db.flush()

        # 2. Xác định mật khẩu Admin theo SEED_MOCK_DATA
        admin_pw: Optional[str] = (settings.ADMIN_PASSWORD or "").strip() or None
        if settings.SEED_MOCK_DATA:
            effective_admin_pw = admin_pw if admin_pw else settings.SEED_MOCK_PASSWORD
            _get_or_create_user_with_subscription(
                db=db,
                email=settings.ADMIN_EMAIL,
                password=effective_admin_pw,
                full_name="System Administrator",
                role="admin",
                status="active",
                plan_id="free",
            )
        else:
            if not admin_pw:
                logger.error(
                    "[Seed] SEED_MOCK_DATA=false nhưng ADMIN_PASSWORD chưa được thiết lập. "
                    "Bỏ qua việc tạo tài khoản admin."
                )
                print(
                    "[Seed Warning] ADMIN_PASSWORD is not set while SEED_MOCK_DATA=false; "
                    "skipping admin creation."
                )
            else:
                _get_or_create_user_with_subscription(
                    db=db,
                    email=settings.ADMIN_EMAIL,
                    password=admin_pw,
                    full_name="System Administrator",
                    role="admin",
                    status="active",
                    plan_id="free",
                )

        # 3. Chỉ tạo mock users khi SEED_MOCK_DATA=true
        if settings.SEED_MOCK_DATA:
            for email, full_name, plan_id, user_status in mock_specs:
                user = _get_or_create_user_with_subscription(
                    db=db,
                    email=email,
                    password=settings.SEED_MOCK_PASSWORD,
                    full_name=full_name,
                    role="user",
                    status=user_status,
                    plan_id=plan_id,
                )
                if email == "nearfull@test.com":
                    _ensure_nearfull_fake_file(db, user)

        db.commit()
        _log_account_summary(db, tracked_emails)
        print("[Seed] Seed data finished successfully!")
    except Exception as e:
        db.rollback()
        print(f"[Seed Error] {e}")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
