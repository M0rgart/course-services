from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: str | None = "e6c1a2b3d4f5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "integration_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "service",
            sa.Enum(
                "MATERIALS",
                "ARTIFACTS",
                name="integrationservice",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "PROCESSING",
                "COMPLETED",
                "FAILED",
                name="integrationjobstatus",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("external_id", sa.String(length=128), nullable=True),
        sa.Column("payload_json", sa.String(), nullable=False),
        sa.Column("result_url", sa.String(length=2048), nullable=True),
        sa.Column("error", sa.String(length=2048), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_integration_jobs_service", "integration_jobs", ["service"])
    op.create_index("ix_integration_jobs_status", "integration_jobs", ["status"])
    op.create_index("ix_integration_jobs_entity_id", "integration_jobs", ["entity_id"])


def downgrade() -> None:
    op.drop_index("ix_integration_jobs_entity_id", table_name="integration_jobs")
    op.drop_index("ix_integration_jobs_status", table_name="integration_jobs")
    op.drop_index("ix_integration_jobs_service", table_name="integration_jobs")
    op.drop_table("integration_jobs")
