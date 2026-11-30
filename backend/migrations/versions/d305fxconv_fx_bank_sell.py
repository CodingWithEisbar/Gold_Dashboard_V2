"""Allow the bank_sell FX convention (Vietcombank posted sell rate) beside reference_mid."""

import sqlalchemy as sa
from alembic import op

revision = "d305fxconv"
down_revision = "d304purity"
branch_labels = None
depends_on = None

NEW = "convention IN ('reference_mid','bank_sell')"
OLD = "convention = 'reference_mid'"
NAME = "ck_fx_snapshots_convention"
# Unnamed constraints from the initial schema that SQLite would lose when it recreates the table.
KEPT = (
    "quality_flag IN ('valid','quarantined')",
    "reference_type IN ('manual','official','sample')",
    "rate > 0 AND rate <= 1000000000000",
)


def postgres_convention_constraints(bind) -> list[str]:
    return list(
        bind.scalars(
            sa.text(
                "SELECT conname FROM pg_constraint WHERE conrelid = 'fx_snapshots'::regclass "
                "AND contype = 'c' AND pg_get_constraintdef(oid) LIKE '%convention%'"
            )
        )
    )


def replace(expression: str, name: str | None):
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for existing in postgres_convention_constraints(bind):
            # Names come from the catalog, never from request input.
            op.drop_constraint(existing, "fx_snapshots", type_="check")
        op.create_check_constraint(name or "fx_snapshots_convention_check", "fx_snapshots", expression)
        return
    constraints = tuple(sa.CheckConstraint(item) for item in KEPT) + (sa.CheckConstraint(expression, name=name),)
    with op.batch_alter_table("fx_snapshots", recreate="always", table_args=constraints):
        pass


def upgrade():
    replace(NEW, NAME)


def downgrade():
    # Snapshots are append-only: never delete observations to make a rollback fit the old schema.
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM fx_snapshots WHERE convention <> 'reference_mid'")):
        raise RuntimeError("fx_snapshots contains bank_sell rows; restore a backup instead of downgrading.")
    replace(OLD, None)
