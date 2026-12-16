"""fields the minutes and claim checking stages need

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-11 22:30:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('statements', sa.Column('position', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('statements', sa.Column('topic', sa.String(length=255), nullable=True))
    op.add_column('statements', sa.Column('priority', sa.String(length=16), nullable=True))
    op.add_column('statements', sa.Column('nli_label', sa.String(length=16), nullable=True))


def downgrade() -> None:
    op.drop_column('statements', 'nli_label')
    op.drop_column('statements', 'priority')
    op.drop_column('statements', 'topic')
    op.drop_column('statements', 'position')
