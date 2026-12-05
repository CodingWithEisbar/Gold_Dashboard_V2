from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from app.config import get_settings


def test_migration_upgrade_downgrade(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'migration.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    cfg = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    command.upgrade(cfg, "head")
    engine = create_engine(url)
    assert len(inspect(engine).get_table_names()) == 9
    command.check(cfg)
    command.downgrade(cfg, "base")
    assert inspect(engine).get_table_names() == ["alembic_version"]
    command.upgrade(cfg, "head")
    engine.dispose()
    get_settings.cache_clear()


def test_fx_convention_migration_allows_only_known_conventions(tmp_path, monkeypatch):
    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    url = f"sqlite:///{tmp_path / 'fx.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    cfg = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    command.upgrade(cfg, "head")
    engine = create_engine(url)
    insert = text(
        "INSERT INTO fx_snapshots (rate, currency, unit, convention, provider_id, source_url, provider_timestamp,"
        " fetched_at, business_date, timezone, raw_payload_hash, quality_flag, reference_type, created_at)"
        " VALUES (:rate, 'VND', 'VND/USD', :convention, 'vcb-fx', 'u', :stamp, :stamp, '2026-11-24',"
        " 'Asia/Ho_Chi_Minh', 'h', :flag, 'official', :stamp)"
    )
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys=OFF"))
        row = dict(rate=26030, convention="bank_sell", stamp="2026-11-24 01:30:00", flag="valid")
        connection.execute(insert, row)
    for bad in ({"convention": "bank_buy"}, {"flag": "unknown"}, {"rate": 0}):
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(insert, {**row, "stamp": "2026-11-24 02:00:00", **bad})
    with pytest.raises(RuntimeError, match="bank_sell"):
        command.downgrade(cfg, "d304purity")
    engine.dispose()
    get_settings.cache_clear()


def test_sjc_bar_purity_migration_fills_only_unknown_fineness(tmp_path, monkeypatch):
    from decimal import Decimal

    from sqlalchemy import text

    url = f"sqlite:///{tmp_path / 'purity.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    cfg = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    command.upgrade(cfg, "d306fxconfirm")
    engine = create_engine(url)
    insert = text(
        "INSERT INTO gold_products (id, provider_id, product_code, name, location, purity, currency, unit, created_at)"
        " VALUES (:id, 'vang-today', :id, :id, 'VN', :purity, 'VND', 'VND/luong', '2026-12-01 00:00:00')"
    )
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys=OFF"))
        for product_id, purity in (
            ("vang-today-dohnl", None), ("vang-today-btsjc", None), ("vang-today-vngsjc", 0.999),
            ("vang-today-dojinhtv", None),
        ):
            connection.execute(insert, {"id": product_id, "purity": purity})

    def purities():
        with engine.connect() as connection:
            rows = connection.execute(text("SELECT id, purity FROM gold_products ORDER BY id")).all()
        return {product_id: (None if purity is None else Decimal(str(purity))) for product_id, purity in rows}

    command.upgrade(cfg, "head")
    assert purities() == {
        "vang-today-btsjc": Decimal("0.9999"), "vang-today-dohnl": Decimal("0.9999"),
        "vang-today-dojinhtv": None, "vang-today-vngsjc": Decimal("0.999"),
    }
    command.downgrade(cfg, "d306fxconfirm")
    assert purities() == {
        "vang-today-btsjc": None, "vang-today-dohnl": None,
        "vang-today-dojinhtv": None, "vang-today-vngsjc": Decimal("0.999"),
    }
    engine.dispose()
    get_settings.cache_clear()
