"""Baseline WhatsFlow PostgreSQL schema synchronized with db.ensure_schema_updates.

Revision ID: 0001_baseline_schema
Revises:
Create Date: 2026-12-31
"""

from db import ensure_schema_updates

revision = "0001_baseline_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    ensure_schema_updates()


def downgrade() -> None:
    # Baseline schema intentionally preserves core production tables.
    pass
