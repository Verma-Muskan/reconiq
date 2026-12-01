"""discrepancy rule and order

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "discrepancies",
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "discrepancies",
        sa.Column("rule_id", sa.String(length=100), server_default=sa.text("''"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("discrepancies", "rule_id")
    op.drop_column("discrepancies", "position")
