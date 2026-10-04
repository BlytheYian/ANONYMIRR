"""add content_item_stat

Revision ID: 3100929a7982
Revises: 358d5fd2256e
Create Date: 2026-09-14 21:37:14.453828

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3100929a7982'
down_revision: Union[str, None] = '358d5fd2256e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('content_item_stat',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('content_item_id', sa.Integer(), nullable=False),
    sa.Column('recorded_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.Column('view_count', sa.Integer(), nullable=True),
    sa.Column('like_count', sa.Integer(), nullable=True),
    sa.Column('comment_count', sa.Integer(), nullable=True),
    sa.Column('source', sa.Enum('scheduled', 'on_visit', name='statsource', native_enum=False), nullable=False),
    sa.ForeignKeyConstraint(['content_item_id'], ['content_item.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_content_item_stat_content_item_id'), 'content_item_stat', ['content_item_id'], unique=False)
    op.create_index('ix_content_item_stat_item_recorded', 'content_item_stat', ['content_item_id', 'recorded_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_content_item_stat_item_recorded', table_name='content_item_stat')
    op.drop_index(op.f('ix_content_item_stat_content_item_id'), table_name='content_item_stat')
    op.drop_table('content_item_stat')
