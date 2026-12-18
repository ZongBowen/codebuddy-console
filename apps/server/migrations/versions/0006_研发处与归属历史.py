"""研发处与归属历史"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "departments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("normalized_name", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", sa.String(), nullable=True),
        sa.CheckConstraint("length(trim(normalized_name)) > 0"),
        sa.CheckConstraint("version >= 1"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("enterprise_id", "id"),
        sa.UniqueConstraint("enterprise_id", "normalized_name"),
    )
    op.create_table(
        "department_assignments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("member_id", sa.Integer(), nullable=False),
        sa.Column("department_id", sa.Integer(), nullable=True),
        sa.Column("department_name", sa.String(), nullable=True),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("valid_from", sa.String(), nullable=False),
        sa.Column("valid_to", sa.String(), nullable=True),
        sa.CheckConstraint("(department_id IS NULL) = (department_name IS NULL)"),
        sa.CheckConstraint("valid_to IS NULL OR valid_to > valid_from"),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "actor_id"],
            ["accounts.enterprise_id", "accounts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "department_id"],
            ["departments.enterprise_id", "departments.id"],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "member_id"],
            ["members.enterprise_id", "members.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("department_assignments", schema=None) as batch_op:
        batch_op.create_index(
            "ix_assignment_history", ["enterprise_id", "member_id", "valid_from"], unique=False
        )
        batch_op.create_index(
            "ix_assignment_roster", ["enterprise_id", "department_id", "valid_to"], unique=False
        )
        batch_op.create_index(
            "uq_assignment_open",
            ["enterprise_id", "member_id"],
            unique=True,
            sqlite_where=sa.text("valid_to IS NULL"),
        )

    op.create_table(
        "department_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("recorded_at", sa.String(), nullable=False),
        sa.Column("request_id", sa.String(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("actor_role", sa.String(), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("member_id", sa.Integer(), nullable=True),
        sa.Column("previous_id", sa.Integer(), nullable=True),
        sa.Column("previous_name", sa.String(), nullable=True),
        sa.Column("department_id", sa.Integer(), nullable=True),
        sa.Column("department_name", sa.String(), nullable=True),
        sa.Column("reason", sa.String(), nullable=True),
        sa.CheckConstraint("(kind = 'departed') = (actor_id IS NULL)"),
        sa.CheckConstraint("(kind IN ('assigned', 'departed')) = (member_id IS NOT NULL)"),
        sa.CheckConstraint("kind IN ('created', 'renamed', 'archived', 'assigned', 'departed')"),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "actor_id"],
            ["accounts.enterprise_id", "accounts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "department_id"],
            ["departments.enterprise_id", "departments.id"],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "member_id"],
            ["members.enterprise_id", "members.id"],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "previous_id"],
            ["departments.enterprise_id", "departments.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("department_events", schema=None) as batch_op:
        batch_op.create_index(
            "ix_department_events", ["enterprise_id", "member_id", "id"], unique=False
        )

    # 旧目录没有本地归属证据，统一从升级时刻开始记录。
    op.execute("""
        INSERT INTO department_assignments (enterprise_id, member_id, valid_from)
        SELECT enterprise_id, id, strftime('%Y-%m-%dT%H:%M:%f000+00:00','now')
        FROM members
    """)


def downgrade() -> None:
    op.drop_table("department_events")
    op.drop_table("department_assignments")
    op.drop_table("departments")
