"""add is_primary to content_item_collaborator

Revision ID: 1c3f84c3ccb9
Revises: c1982e606efc
Create Date: 2026-09-13 14:41:50.114003

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '1c3f84c3ccb9'
down_revision: Union[str, None] = 'c1982e606efc'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'content_item_collaborator',
        sa.Column('is_primary', sa.Boolean(), nullable=False, server_default=sa.text('0')),
    )


def downgrade() -> None:
    op.drop_column('content_item_collaborator', 'is_primary')
