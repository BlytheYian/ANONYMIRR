"""add history sync cursor

Revision ID: a91d45c27e30
Revises: 8d7c3a91e4f2
Create Date: 2026-10-01

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a91d45c27e30"
down_revision: Union[str, None] = "8d7c3a91e4f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("watch_target", sa.Column("history_sync_cursor", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("watch_target", "history_sync_cursor")
