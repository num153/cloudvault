import logging
import uuid
from datetime import date, datetime
from typing import Dict, Optional
from sqlalchemy.orm import Session

from app.models.billing import UsageDaily
from app.models.identity import User
from app.services.storage_service import get_used_storage

logger = logging.getLogger(__name__)


def snapshot_daily_usage(
    db: Session,
    target_date: Optional[date] = None,
) -> Dict[str, int | str]:
    """
    Chốt dung lượng đang sử dụng của từng user vào bảng usage_daily (1 dòng/user/ngày UTC).
    Tái sử dụng get_used_storage; nếu đã có bản ghi của ngày đó thì cập nhật (idempotent).
    """
    snap_date = target_date or datetime.utcnow().date()
    day_dt = datetime(snap_date.year, snap_date.month, snap_date.day)

    users = db.query(User).all()
    created = 0
    updated = 0

    for user in users:
        used_bytes = get_used_storage(db=db, user_id=user.id)
        existing = (
            db.query(UsageDaily)
            .filter(
                UsageDaily.user_id == user.id,
                UsageDaily.date == day_dt,
            )
            .first()
        )
        if existing:
            existing.storage_bytes = used_bytes
            updated += 1
        else:
            db.add(
                UsageDaily(
                    id=f"usg_{uuid.uuid4().hex[:12]}",
                    user_id=user.id,
                    date=day_dt,
                    storage_bytes=used_bytes,
                    egress_bytes=0,
                    request_count=0,
                )
            )
            created += 1

    db.commit()
    summary = {
        "date": snap_date.isoformat(),
        "total_users": len(users),
        "created": created,
        "updated": updated,
    }
    logger.info("[Metering] Snapshot usage_daily completed: %s", summary)
    return summary
