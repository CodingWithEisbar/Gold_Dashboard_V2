"""SJC bar quotes from the public feed are 99.99% fine, so they qualify for premium.

seed_catalog only inserts missing products; existing databases need this data fix.
"""

import sqlalchemy as sa
from alembic import op

revision = "d307sjcpurity"
down_revision = "d306fxconfirm"
branch_labels = None
depends_on = None

PRODUCT_IDS = (
    "vang-today-dohnl",
    "vang-today-dohcml",
    "vang-today-btsjc",
    "vang-today-vngsjc",
    "vang-today-viettinmsjc",
)


def upgrade():
    # Only fill unknown fineness; never overwrite a value set by an operator.
    op.get_bind().execute(
        sa.text("UPDATE gold_products SET purity = 0.9999 WHERE id IN :ids AND purity IS NULL")
        .bindparams(sa.bindparam("ids", expanding=True)),
        {"ids": list(PRODUCT_IDS)},
    )


def downgrade():
    op.get_bind().execute(
        sa.text("UPDATE gold_products SET purity = NULL WHERE id IN :ids AND purity = 0.9999")
        .bindparams(sa.bindparam("ids", expanding=True)),
        {"ids": list(PRODUCT_IDS)},
    )
