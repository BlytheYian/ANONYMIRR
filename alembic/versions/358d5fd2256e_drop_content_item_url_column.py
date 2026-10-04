"""drop content_item url column

Revision ID: 358d5fd2256e
Revises: 1c3f84c3ccb9
Create Date: 2026-09-13 17:41:36.742012

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '358d5fd2256e'
down_revision: Union[str, None] = '1c3f84c3ccb9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_column('content_item', 'url')


def downgrade() -> None:
    op.add_column('content_item', sa.Column('url', sa.VARCHAR(length=500), nullable=False))
