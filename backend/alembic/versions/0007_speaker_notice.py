"""why a meeting has no speaker labels

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-18 17:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('meetings', sa.Column('speaker_notice', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('meetings', 'speaker_notice')
