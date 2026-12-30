"""
Script chạy tay MỘT LẦN để cập nhật giá vượt mức (price_per_extra_gb)
của các gói Basic và Pro từ 2000 -> 3000 VND/GB/tháng trong DB đang chạy.

Cách chạy trong container backend:
    docker compose exec backend python scripts/update_plan_prices.py
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.database import SessionLocal
from app.models.billing import Plan

TARGET_PRICE_PER_EXTRA_GB = 3000
TARGET_PLAN_IDS = ("basic", "pro")


def main() -> None:
    db = SessionLocal()
    try:
        plans = (
            db.query(Plan)
            .filter(Plan.id.in_(TARGET_PLAN_IDS))
            .order_by(Plan.quota_gb.asc())
            .all()
        )
        if not plans:
            print("Không tìm thấy gói 'basic' hoặc 'pro' trong database.")
            return

        print("=== DỰ KIẾN CẬP NHẬT GIÁ VƯỢT MỨC (price_per_extra_gb) ===")
        for plan in plans:
            current_val = int(plan.price_per_extra_gb or 0)
            print(
                f"- {plan.id} ({plan.name}): "
                f"trước = {current_val} VND/GB -> sau = {TARGET_PRICE_PER_EXTRA_GB} VND/GB"
            )

        confirm = input("\nXác nhận ghi thay đổi vào database? (y/N): ").strip().lower()
        if confirm not in ("y", "yes"):
            print("Đã hủy. Không có thay đổi nào được ghi.")
            return

        for plan in plans:
            plan.price_per_extra_gb = TARGET_PRICE_PER_EXTRA_GB

        db.commit()
        print("\nCập nhật thành công! Giá trị hiện tại trong database:")
        for plan in plans:
            db.refresh(plan)
            print(f"- {plan.id} ({plan.name}): {int(plan.price_per_extra_gb)} VND/GB")
    except Exception as exc:
        db.rollback()
        print(f"Lỗi khi cập nhật: {exc}")
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    main()
