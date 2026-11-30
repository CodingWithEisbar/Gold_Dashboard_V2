"""Record the last hourly poll that confirmed the daily FX rate was still in force."""

import sqlalchemy as sa
from alembic import op

revision = "d306fxconfirm"
down_revision = "d305fxconv"
branch_labels = None
depends_on = None


def upgrade():
    # Nullable and derived on every reconcile: existing rows are filled by the next worker run.
    op.add_column("daily_reference_prices", sa.Column("fx_confirmed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    with op.batch_alter_table("daily_reference_prices") as batch:
        batch.drop_column("fx_confirmed_at")
