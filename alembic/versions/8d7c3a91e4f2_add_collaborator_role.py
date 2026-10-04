"""add collaborator role

Revision ID: 8d7c3a91e4f2
Revises: f7724dee68ef
Create Date: 2026-10-01

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "8d7c3a91e4f2"
down_revision: Union[str, None] = "f7724dee68ef"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("content_item_collaborator", sa.Column("role", sa.String(length=100), nullable=True))


def downgrade() -> None:
    op.drop_column("content_item_collaborator", "role")
