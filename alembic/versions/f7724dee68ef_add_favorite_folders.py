"""add favorite folders

Revision ID: f7724dee68ef
Revises: 3100929a7982
Create Date: 2026-09-17 00:25:29.367356

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f7724dee68ef'
down_revision: Union[str, None] = '3100929a7982'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('favorite_folder',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=50), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('favorite',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('folder_id', sa.Integer(), nullable=False),
    sa.Column('content_item_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.ForeignKeyConstraint(['content_item_id'], ['content_item.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['folder_id'], ['favorite_folder.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('folder_id', 'content_item_id')
    )
    op.create_index(op.f('ix_favorite_content_item_id'), 'favorite', ['content_item_id'], unique=False)
    op.create_index(op.f('ix_favorite_folder_id'), 'favorite', ['folder_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_favorite_folder_id'), table_name='favorite')
    op.drop_index(op.f('ix_favorite_content_item_id'), table_name='favorite')
    op.drop_table('favorite')
    op.drop_table('favorite_folder')
