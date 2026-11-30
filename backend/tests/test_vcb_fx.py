import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_provider_http import mock_http

from app.config import Settings
from app.db import get_db
from app.ingestion.service import ingest, reconcile_day
from app.jobs.collect_daily import collect_source, run_collection
from app.main import app
from app.models import DailyReferencePrice, DataSource, FxSnapshot, IngestionRun
from app.providers import safe_http as http
from app.providers import vcb_fx
from app.providers.base import Observation
from app.providers.safe_http import SourceUnavailable
from app.providers.vang_today import parse_prices, parse_spot
from app.providers.vcb_fx import VcbFxProvider, parse_rates

DAY = date(2026, 11, 24)
UPDATED = "2026-11-24T08:30:00+07:00"
NOW = datetime(2026, 11, 24, 11, tzinfo=UTC)  # 18:00 Vietnam
PRODUCT = "vang-today-sjl1l10"


def table(updated=UPDATED, **usd):
    row = {"currencyName": "US DOLLAR", "currencyCode": "USD", "cash": "25620.00", "transfer": "25650.00",
           "sell": "26030.00", "icon": "/flag.svg"}
    row.update(usd)
    return {
        "Count": 2, "Date": "2026-11-24T00:00:00", "UpdatedDate": updated,
        "Data": [row, {"currencyCode": "EUR", "cash": "27504.85", "transfer": "27782.68", "sell": "28955.70"}],
    }


def raw(data) -> bytes:
    return json.dumps(data).encode()


@pytest.fixture
def licensed(db):
    db.get(DataSource, vcb_fx.SOURCE_ID).license_status = "licensed"
    db.commit()


def enabled() -> Settings:
    return Settings(app_env="test", database_url="sqlite://", fx_vcb_enabled=True, fx_vcb_license_confirmed=True)


def test_parse_keeps_sell_rate_convention_and_vietnam_offset():
    obs = parse_rates(raw(table()), now=NOW)
    assert obs.kind == "fx" and obs.provider_id == "vcb-fx" and obs.unit == "VND/USD"
    assert obs.value == Decimal("26030.00") and obs.convention == "bank_sell"
    assert obs.reference_type == "official"
    assert obs.provider_timestamp.isoformat() == UPDATED
    assert obs.provider_timestamp.utcoffset() == timedelta(hours=7)
    # Other currencies or display fields changing must not alter the USD fingerprint.
    other = table()
    other["Data"][1]["sell"] = "29999.00"
    other["Data"][0]["icon"] = "/new.svg"
    assert parse_rates(raw(other), now=NOW).raw_payload_hash == obs.raw_payload_hash
    assert parse_rates(raw(table(sell="26040.00")), now=NOW).raw_payload_hash != obs.raw_payload_hash


@pytest.mark.parametrize(
    "payload",
    [
        b"<html>maintenance</html>",
        b"[]",
        raw({"Data": []}),
        raw(table(sell="26,030.00")),
        raw(table(sell="NaN")),
        raw(table(sell="-26030")),
        raw(table(sell="2.603E4")),
        raw(table(sell=26030)),
        raw(table(sell="26.03")),  # scale changed to thousand VND
        raw(table(sell="25000.00")),  # sell below transfer: fields swapped
        raw(table(updated="2026-11-24T08:30:00")),  # naive
        raw(table(updated="2026-11-24T01:30:00+00:00")),  # not Vietnam local time
        raw(table(updated=None)),
        raw({**table(), "Data": [table()["Data"][1]]}),  # USD missing
        raw({**table(), "Data": [table()["Data"][0], table()["Data"][0]]}),  # ambiguous USD
    ],
)
def test_malformed_payload_is_rejected_without_leaking_content(payload):
    with pytest.raises(SourceUnavailable, match="^provider_schema_changed$"):
        parse_rates(payload, now=NOW)


def test_future_and_stale_timestamps_are_rejected():
    with pytest.raises(SourceUnavailable, match="provider_timestamp_in_future"):
        parse_rates(raw(table(updated="2026-11-24T23:00:00+07:00")), now=NOW)
    with pytest.raises(SourceUnavailable, match="provider_stale"):
        parse_rates(raw(table()), now=NOW + timedelta(days=8))


def test_convention_cannot_be_relabelled():
    base = dict(kind="fx", provider_timestamp=NOW, value=Decimal("26030"), unit="VND/USD",
                reference_type="manual", raw_payload_hash="a" * 64)
    with pytest.raises(ValueError, match="bank_sell"):
        Observation(provider_id="manual-fx", convention="bank_sell", **base)
    with pytest.raises(ValueError, match="bank_sell"):
        Observation(provider_id="vcb-fx", convention="reference_mid", **base)
    with pytest.raises(ValueError, match="bank_sell"):
        Observation(provider_id="vcb-fx", **base)


def test_provider_is_disabled_by_default_and_needs_rights(monkeypatch):
    monkeypatch.setattr(vcb_fx, "fetch_vcb_fx", lambda *a: pytest.fail("must not fetch"))
    with pytest.raises(SourceUnavailable, match="source_disabled"):
        VcbFxProvider(Settings(app_env="test", database_url="sqlite://")).fetch()
    with pytest.raises(SourceUnavailable, match="data_rights_not_confirmed"):
        VcbFxProvider(Settings(app_env="test", database_url="sqlite://", fx_vcb_enabled=True)).fetch()


def test_provider_requests_vietnam_calendar_day(monkeypatch):
    requested = {}
    now = datetime.now(UTC)
    updated = now.astimezone(vcb_fx.VN).replace(microsecond=0).isoformat()

    def fetch(timeout, allowlist, day):
        requested.update(timeout=timeout, allowlist=allowlist, day=day)
        return raw(table(updated=updated))

    monkeypatch.setattr(vcb_fx, "fetch_vcb_fx", fetch)
    [obs] = VcbFxProvider(enabled()).fetch()
    assert requested["day"] == now.astimezone(vcb_fx.VN).date()
    assert requested["timeout"] == 10 and "www.vietcombank.com.vn" in requested["allowlist"]
    assert obs.value == Decimal("26030.00")


def test_http_fixed_endpoint_allowlist_and_timeout(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, headers={"content-type": "application/json; charset=utf-8"}, content=b"{}")

    mock_http(monkeypatch, handler)
    assert http.fetch_vcb_fx(10, http.VCB_HOST, DAY) == b"{}"
    assert requests[0].headers["Host"] == "www.vietcombank.com.vn"
    assert requests[0].url.path == "/api/exchangerates" and requests[0].url.params["date"] == "2026-11-24"
    with pytest.raises(SourceUnavailable, match="host_not_allowed"):
        http.fetch_vcb_fx(10, "www.vang.today", DAY)


def test_http_timeout_is_bounded_and_sanitized(monkeypatch):
    def timeout(request):
        raise httpx.ConnectTimeout("timed out", request=request)

    mock_http(monkeypatch, timeout)
    with pytest.raises(SourceUnavailable, match="transport_failed"):
        http.fetch_vcb_fx(10, http.VCB_HOST, DAY)


def test_collect_is_idempotent_and_records_failures(db, licensed, monkeypatch):
    settings = enabled()
    reply = {"data": table()}
    monkeypatch.setattr(VcbFxProvider, "fetch", lambda self: [parse_rates(raw(reply["data"]), now=NOW)])
    assert collect_source(db, "vcb-fx", settings, now=NOW, hourly=True)["inserted"] == 1
    # Same posted rate an hour later: no new snapshot.
    second = collect_source(db, "vcb-fx", settings, now=NOW + timedelta(hours=1), hourly=True)
    assert second["inserted"] == 0 and second["duplicates"] == 1
    assert collect_source(db, "vcb-fx", settings, now=NOW + timedelta(minutes=70), hourly=True)["status"] == "skipped"
    reply["data"] = table(updated="2026-11-24T14:00:00+07:00", sell="26050.00")
    assert collect_source(db, "vcb-fx", settings, now=NOW + timedelta(hours=2), hourly=True)["inserted"] == 1
    rows = db.scalars(select(FxSnapshot).order_by(FxSnapshot.provider_timestamp)).all()
    assert [(r.rate, r.convention, r.business_date) for r in rows] == [
        (Decimal("26030.00"), "bank_sell", DAY), (Decimal("26050.00"), "bank_sell", DAY)
    ]
    assert rows[0].source_url == "https://www.vietcombank.com.vn/api/exchangerates"

    def unavailable(self):
        raise SourceUnavailable("transport_failed")

    monkeypatch.setattr(VcbFxProvider, "fetch", unavailable)
    failed = collect_source(db, "vcb-fx", settings, now=NOW + timedelta(hours=3), hourly=True)
    assert failed == {**failed, "status": "source_unavailable", "error_code": "transport_failed"}
    assert db.get(DataSource, "vcb-fx").last_error_code == "transport_failed"
    assert db.scalar(select(IngestionRun).order_by(IngestionRun.id.desc())).error_code == "transport_failed"


def test_unlicensed_catalog_blocks_collection(db, monkeypatch):
    monkeypatch.setattr(VcbFxProvider, "fetch", lambda self: pytest.fail("must not fetch"))
    result = collect_source(db, "vcb-fx", enabled(), now=NOW)
    assert result["error_code"] == "license_not_approved_in_catalog"


def test_daily_job_replaces_csv_reminder_only_when_enabled(db, licensed, monkeypatch):
    monkeypatch.setattr("app.jobs.collect_daily.ACTIVE_SOURCES", ())  # no real network in tests
    monkeypatch.setattr(VcbFxProvider, "fetch", lambda self: [parse_rates(raw(table()), now=NOW)])
    results, code = run_collection(db, Settings(app_env="test", database_url="sqlite://"))
    assert [r["provider_id"] for r in results] == ["manual-fx"] and code == 3
    results, code = run_collection(db, enabled())
    assert code == 0
    ids = [r["provider_id"] for r in results]
    assert "manual-fx" not in ids and next(r for r in results if r["provider_id"] == "vcb-fx")["status"] == "success"


def market(gold_at: str, spot_delay_seconds: int = 600):
    stamp = int(datetime.fromisoformat(gold_at).timestamp())
    gold = parse_prices(raw({"success": True, "timestamp": stamp, "prices": {
        "SJL1L10": {"currency": "VND", "buy": 148000000, "sell": 150000000}}}))
    spot = parse_spot(raw({"success": True, "type": "XAUUSD", "timestamp": stamp + spot_delay_seconds,
                           "buy": 4000, "sell": 0}))
    return [*gold, spot]


def fx_at(updated: str, sell: str = "26030") -> Observation:
    return Observation(kind="fx", provider_id="vcb-fx", provider_timestamp=datetime.fromisoformat(updated),
                       value=Decimal(sell), unit="VND/USD", reference_type="official", convention="bank_sell",
                       raw_payload_hash=hashlib.sha256(f"{updated}|{sell}".encode()).hexdigest())


def load_day(db, settings, *, fx_updated=UPDATED, gold_at="2026-11-24T17:30:00+07:00"):
    ingest(db, [*market(gold_at), fx_at(fx_updated)], settings, now=NOW + timedelta(days=30))


def premium_rows(db, start=DAY, end=DAY):
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            query = f"product_id={PRODUCT}&from={start}&to={end}"
            history = client.get(f"/api/v1/premiums/history?{query}").json()
            stats = client.get(f"/api/v1/premiums/statistics?{query}").json()
            status = client.get("/api/v1/data-sources/status").json()["data"]
    finally:
        app.dependency_overrides.clear()
    return history, stats, status


def test_premium_uses_same_day_vcb_rate_and_vang_today_spot(db, licensed, settings):
    load_day(db, settings)
    reconcile_day(db, DAY, settings)
    db.commit()
    history, stats, status = premium_rows(db)
    [row] = history["data"]
    world = Decimal("4000") * Decimal("26030") * Decimal("37.5") / Decimal("31.1034768")
    assert row["premium"] is not None
    assert abs(Decimal(row["premium"]["world_reference_vnd_per_luong"]) - world) < Decimal("0.000001")
    assert row["spot"]["source"] == "vang-today-xauusd"
    assert row["fx"] == {**row["fx"], "source": "vcb-fx", "convention": "bank_sell", "value": "26030.00000000"}
    # FX posted at 08:30 is valid for the 18:00 close, but flagged as not time-aligned.
    assert row["premium_status"] == "indicative_daily" and row["timestamp_skew_seconds"] == 9 * 3600 + 600
    assert stats["data"]["count"] == 1
    assert any("bank_sell" in item for item in history["assumptions"])
    vcb = next(item for item in status if item["id"] == "vcb-fx")
    assert vcb["license_status"] == "licensed" and vcb["latest_observed_at"] is not None


def test_day_without_update_uses_latest_earlier_rate_and_flags_it(db, licensed, settings):
    # Monday's rate is reused on Tuesday when Tuesday has none; the response says so.
    load_day(db, settings, fx_updated="2026-11-23T08:30:00+07:00")
    reconcile_day(db, DAY, settings)
    db.commit()
    history, stats, _ = premium_rows(db)
    [row] = history["data"]
    assert row["premium"] is not None and stats["data"]["count"] == 1
    assert row["fx"] == {**row["fx"], "carried_forward": True, "rate_date": "2026-11-23", "confirmed_at": None}
    assert row["premium_status"] == "indicative_daily"


def test_carry_is_bounded_configurable_and_never_uses_a_rate_after_close(db, licensed, settings):
    load_day(db, settings, fx_updated="2026-11-16T08:30:00+07:00")  # 8 days before DAY
    ingest(db, [fx_at("2026-11-24T23:00:00+07:00")], settings, now=NOW + timedelta(days=30))  # after close
    reconcile_day(db, DAY, settings)
    assert db.scalar(select(DailyReferencePrice)).fx_snapshot_id is None
    reconcile_day(db, DAY, Settings(app_env="test", database_url="sqlite://", fx_max_carry_days=8))
    fx = db.get(FxSnapshot, db.scalar(select(DailyReferencePrice)).fx_snapshot_id)
    assert fx.business_date == date(2026, 11, 16)
    # 0 restores the strict same-day rule.
    strict = Settings(app_env="test", database_url="sqlite://", fx_max_carry_days=0)
    ingest(db, [fx_at("2026-11-23T08:30:00+07:00")], settings, now=NOW + timedelta(days=30))
    reconcile_day(db, DAY, strict)
    assert db.scalar(select(DailyReferencePrice)).fx_snapshot_id is None


def test_same_day_rate_beats_carried_rate_from_any_source(db, licensed, settings):
    load_day(db, settings)  # VCB rate on DAY
    manual = Observation(kind="fx", provider_id="manual-fx", provider_timestamp=datetime(2026, 11, 23, 9, tzinfo=UTC),
                         value=Decimal("25840"), unit="VND/USD", reference_type="manual", raw_payload_hash="d" * 64)
    ingest(db, [manual], settings, rights_confirmed=True, now=NOW)
    reconcile_day(db, DAY, settings)
    fx = db.get(FxSnapshot, db.scalar(select(DailyReferencePrice)).fx_snapshot_id)
    assert (fx.provider_id, fx.business_date) == ("vcb-fx", DAY)


@pytest.mark.parametrize(
    ("fx_updated", "day", "carried"),
    [("2026-11-24T08:30:00+07:00", "2026-11-24", False), ("2026-11-21T08:30:00+07:00", "2026-11-22", True)],
)
def test_skew_uses_latest_hourly_vcb_confirmation(db, licensed, monkeypatch, fx_updated, day, carried):
    """Weekday rate posted 08:30, and Sunday reusing Saturday's: both re-confirmed by the 17:00 poll."""
    settings = enabled()
    close_day = date.fromisoformat(day)
    vn = vcb_fx.VN

    def poll(hour: int):
        at = datetime.combine(close_day, datetime.min.time(), vn).replace(hour=hour).astimezone(UTC)
        monkeypatch.setattr(VcbFxProvider, "fetch",
                            lambda self: [parse_rates(raw(table(updated=fx_updated)), now=at)])
        return collect_source(db, "vcb-fx", settings, now=at, hourly=True)

    assert poll(9)["status"] == "success"
    ingest(db, market(f"{day}T17:20:00+07:00", spot_delay_seconds=300), settings, now=NOW + timedelta(days=30))
    assert poll(17)["status"] == "success"
    assert poll(19)["status"] == "success"  # after the close: never used for that day's skew
    assert db.scalar(select(FxSnapshot.id).where(FxSnapshot.id > 1)) is None  # no duplicate rate rows
    db.commit()
    history, stats, _ = premium_rows(db, close_day, close_day)
    [row] = history["data"]
    def parsed(value: str) -> datetime:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))

    # observed_at stays VCB's own UpdatedDate; confirmed_at is the 17:00 Vietnam poll.
    assert parsed(row["fx"]["observed_at"]) == datetime.fromisoformat(fx_updated)
    assert parsed(row["fx"]["confirmed_at"]) == datetime.combine(close_day, datetime.min.time(), vn).replace(hour=17)
    assert row["fx"]["carried_forward"] is carried
    # gold 17:20, spot 17:25, FX confirmed 17:00 → 25 minutes, within the 30-minute tolerance.
    assert row["timestamp_skew_seconds"] == 25 * 60 and row["premium_status"] == "aligned_daily"
    assert stats["data"]["count"] == 1


def test_csv_import_time_is_not_an_fx_confirmation(db, settings):
    from app.ingestion.service import record_run

    manual = Observation(kind="fx", provider_id="manual-fx", provider_timestamp=datetime(2026, 11, 24, 2, tzinfo=UTC),
                         value=Decimal("25840"), unit="VND/USD", reference_type="manual", raw_payload_hash="e" * 64)
    ingest(db, [*market("2026-11-24T17:30:00+07:00"), manual], settings, rights_confirmed=True, now=NOW)
    record_run(db, "manual-fx", "success", started_at=NOW - timedelta(minutes=5))
    reconcile_day(db, DAY, settings)
    row = db.scalar(select(DailyReferencePrice))
    assert row.fx_snapshot_id is not None and row.fx_confirmed_at is None


def test_manual_reference_mid_keeps_priority_over_bank_sell(db, licensed, settings):
    load_day(db, settings)
    manual = Observation(kind="fx", provider_id="manual-fx", provider_timestamp=datetime(2026, 11, 24, 9, tzinfo=UTC),
                         value=Decimal("25840"), unit="VND/USD", reference_type="manual", raw_payload_hash="c" * 64)
    ingest(db, [manual], settings, rights_confirmed=True, now=NOW)
    reconcile_day(db, DAY, settings)
    fx = db.get(FxSnapshot, db.scalar(select(DailyReferencePrice)).fx_snapshot_id)
    assert (fx.provider_id, fx.convention) == ("manual-fx", "reference_mid")
