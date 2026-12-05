"""Add status and actual_size to files table

Revision ID: 001_add_file_status_actual_size
Revises: 
Create Date: 2026-12-04

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "001_add_file_status_actual_size"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "files",
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default="pending",
        ),
    )
    op.add_column(
        "files",
        sa.Column("actual_size", sa.BigInteger(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("files", "actual_size")
    op.drop_column("files", "status")
