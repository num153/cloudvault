"""
Script chạy tay để chốt dung lượng sử dụng hằng ngày vào bảng usage_daily.
Hỗ trợ truyền --date YYYY-MM-DD để tạo dữ liệu thử nghiệm cho module Billing.

Ví dụ:
    docker compose exec backend python scripts/snapshot_usage.py
    docker compose exec backend python scripts/snapshot_usage.py --date 2026-12-15
"""
import argparse
import os
import sys
from datetime import date

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.database import SessionLocal
from app.services.metering import snapshot_daily_usage


def main() -> None:
    parser = argparse.ArgumentParser(description="Snapshot daily storage usage into usage_daily")
    parser.add_argument(
        "--date",
        type=str,
        default=None,
        help="Ngày cần chốt theo định dạng YYYY-MM-DD (mặc định: hôm nay UTC)",
    )
    args = parser.parse_args()

    target_date = None
    if args.date:
        try:
            target_date = date.fromisoformat(args.date)
        except ValueError:
            print(f"[Error] Định dạng ngày không hợp lệ: '{args.date}'. Hãy dùng YYYY-MM-DD.")
            sys.exit(1)

    db = SessionLocal()
    try:
        result = snapshot_daily_usage(db=db, target_date=target_date)
        print(
            f"[Usage Snapshot] date={result['date']} | "
            f"total_users={result['total_users']} | "
            f"created={result['created']} | updated={result['updated']}"
        )
    except Exception as exc:
        db.rollback()
        print(f"[Usage Snapshot Error] {exc}")
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    main()
