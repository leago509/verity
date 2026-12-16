"""names mentioned in the transcript

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-05 10:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('meetings', sa.Column('mentioned_names', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('meetings', 'mentioned_names')
