from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    DailyReferencePrice,
    DataSource,
    FuturesSnapshot,
    FxSnapshot,
    GoldProduct,
    IngestionRun,
    QuoteSnapshot,
    SpotSnapshot,
)
from app.providers.base import Observation

VN = ZoneInfo("Asia/Ho_Chi_Minh")
MODELS = {"gold": QuoteSnapshot, "spot": SpotSnapshot, "fx": FxSnapshot, "future": FuturesSnapshot}
# Explicit, ordered reference series for the daily close. The chosen source and convention are
# exposed with every premium; there is no other fallback and never a value from another day.
SPOT_PRIORITY = ("manual-spot", "metals-dev", "vang-today-xauusd")
FX_PRIORITY = (("manual-fx", "reference_mid"), ("vcb-fx", "bank_sell"))
# Only polled feeds have hourly confirmations; a CSV import run is not an observation time.
POLLED_FX_SOURCES = frozenset({"vcb-fx"})


def lock_ingestion(session: Session) -> None:
    if session.bind.dialect.name == "postgresql":
        # Serializes all writers, including imports and scheduled jobs. Released on transaction end.
        session.execute(text("SELECT pg_advisory_xact_lock(74198014)"))


def ingest(
    session: Session,
    observations: list[Observation],
    settings: Settings,
    *,
    rights_confirmed: bool = False,
    now: datetime | None = None,
) -> dict:
    """Caller owns commit; all rows in one batch are atomic. Never mutates an existing snapshot."""
    lock_ingestion(session)
    now = now or datetime.now(UTC)
    counts = {"inserted": 0, "duplicates": 0, "quarantined": 0}
    threshold = Decimal(settings.outlier_threshold_pct)
    if not threshold.is_finite() or not Decimal("0") < threshold <= Decimal("100"):
        raise ValueError("Ngưỡng quarantine không hợp lệ")
    for obs in sorted(observations, key=lambda item: item.provider_timestamp):
        source = session.get(DataSource, obs.provider_id)
        if source is None:
            raise ValueError("provider_id chưa có trong catalog")
        if obs.reference_type == "sample" and settings.app_env == "production":
            raise ValueError("Cấm SAMPLE DATA trong production")
        if obs.reference_type == "manual" and not rights_confirmed:
            raise ValueError("CSV cần xác nhận quyền sử dụng dữ liệu")
        if obs.reference_type == "official" and not source.allows_collection:
            raise ValueError("Nguồn official chưa được cấp phép")
        if obs.provider_timestamp > now + timedelta(minutes=5):
            raise ValueError("Timestamp nằm trong tương lai")
        model = MODELS[obs.kind]
        filters = [model.provider_id == obs.provider_id]
        if obs.kind == "gold":
            product = session.get(GoldProduct, obs.product_id)
            if product is None or product.provider_id != obs.provider_id:
                raise ValueError("Sai provider/product/region")
            filters.append(model.product_id == obs.product_id)
        if obs.kind == "future":
            filters.append(model.contract == obs.contract)
        convention = obs.convention or "reference_mid"
        if obs.kind == "fx":
            filters.append(model.convention == convention)
        existing = session.scalar(
            select(model).where(*filters, model.provider_timestamp == obs.provider_timestamp)
        )
        if existing:
            if existing.raw_payload_hash != obs.raw_payload_hash:
                raise ValueError("Conflicting duplicate: cần reconciliation, không ghi đè snapshot")
            counts["duplicates"] += 1
            counts["quarantined"] += int(existing.quality_flag == "quarantined")
            continue
        previous = session.scalar(
            select(model)
            .where(*filters, model.quality_flag == "valid", model.provider_timestamp < obs.provider_timestamp)
            .order_by(model.provider_timestamp.desc())
            .limit(1)
        )
        current_value = obs.ask if obs.kind == "gold" else obs.value
        previous_value = None
        if previous:
            previous_value = (
                previous.ask
                if obs.kind == "gold"
                else (previous.rate if obs.kind == "fx" else previous.price)
            )
        outlier = bool(previous_value and abs(current_value / previous_value - 1) * 100 > threshold)
        if obs.kind == "gold" and previous and previous.bid > 0:
            outlier = outlier or abs(obs.bid / previous.bid - 1) * 100 > threshold
        payload = dict(
            provider_id=obs.provider_id,
            source_url=source.source_url,
            provider_timestamp=obs.provider_timestamp,
            fetched_at=now,
            business_date=obs.provider_timestamp.astimezone(VN).date(),
            raw_payload_hash=obs.raw_payload_hash,
            reference_type=obs.reference_type,
            quality_flag="quarantined" if outlier else "valid",
            quality_reason="price_jump_requires_review" if outlier else None,
        )
        if obs.kind == "gold":
            payload.update(product_id=obs.product_id, bid=obs.bid, ask=obs.ask, time_basis=obs.time_basis)
        else:
            payload["rate" if obs.kind == "fx" else "price"] = obs.value
        if obs.kind == "future":
            payload["contract"] = obs.contract
        if obs.kind == "fx":
            payload["convention"] = convention
        session.add(model(**payload))
        session.flush()
        counts["inserted"] += 1
        counts["quarantined"] += int(outlier)
    return counts


def record_run(
    session: Session,
    provider_id: str,
    status: str,
    *,
    counts=None,
    error_code=None,
    started_at: datetime | None = None,
) -> None:
    now = datetime.now(UTC)
    session.add(
        IngestionRun(
            provider_id=provider_id,
            status=status,
            started_at=started_at or now,
            finished_at=now,
            error_code=error_code,
            **(counts or {}),
        )
    )
    source = session.get(DataSource, provider_id)
    if source:
        if status == "success":
            source.last_success_at = now
            source.last_error_code = None
        else:
            source.last_error_code = error_code or status


def close_cutoff(day: date, settings: Settings) -> datetime:
    return datetime.combine(day, time(settings.daily_close_hour), VN).astimezone(UTC)


def select_snapshot(
    session: Session,
    model,
    day: date,
    settings: Settings,
    *,
    posted_rate: bool = False,
    earliest_day: date | None = None,
    **filters,
):
    cutoff = close_cutoff(day, settings)
    statement = (
        select(model)
        .filter_by(**filters)
        .where(
            model.business_date.between(earliest_day or day, day),
            model.quality_flag == "valid",
            model.provider_timestamp <= cutoff,
        )
    )
    if not posted_rate:
        statement = statement.where(
            model.provider_timestamp >= cutoff - timedelta(minutes=settings.daily_max_lag_minutes)
        )
    # A posted FX rate stays in force until the next update, so it is selected from anywhere
    # earlier on the business date (or, when carried, from the most recent earlier day).
    if settings.app_env == "production":
        statement = statement.where(model.reference_type != "sample")
    return session.scalar(statement.order_by(model.provider_timestamp.desc(), model.id.desc()).limit(1))


def select_fx(session: Session, day: date, settings: Settings) -> FxSnapshot | None:
    """Same-day posted rate by priority; otherwise the most recent rate of the last N days.

    The carried rate keeps its own business_date, so the API can show it is not from `day`.
    """
    earliest = day - timedelta(days=settings.fx_max_carry_days)
    candidates = [
        snapshot
        for provider_id, convention in FX_PRIORITY
        if (
            snapshot := select_snapshot(
                session,
                FxSnapshot,
                day,
                settings,
                posted_rate=True,
                earliest_day=earliest,
                provider_id=provider_id,
                convention=convention,
            )
        )
    ]
    same_day = [snapshot for snapshot in candidates if snapshot.business_date == day]
    if same_day:
        return same_day[0]
    return max(candidates, key=lambda snapshot: (snapshot.provider_timestamp, snapshot.id), default=None)


def fx_confirmation(session: Session, fx: FxSnapshot, day: date, settings: Settings) -> datetime | None:
    """Latest successful poll of this FX source at or before the close that saw this rate in force.

    A success run started after the rate's own timestamp and before the close fetched exactly this
    snapshot: a newer valid rate before the close would have been selected instead, and a
    quarantined one makes the run non-successful. Manual CSV rates have no polls.
    """
    if fx.provider_id not in POLLED_FX_SOURCES:
        return None
    return session.scalar(
        select(IngestionRun.started_at)
        .where(
            IngestionRun.provider_id == fx.provider_id,
            IngestionRun.status == "success",
            IngestionRun.started_at >= fx.provider_timestamp,
            IngestionRun.started_at <= close_cutoff(day, settings),
        )
        .order_by(IngestionRun.started_at.desc())
        .limit(1)
    )


def reconcile_day(session: Session, day: date, settings: Settings) -> int:
    lock_ingestion(session)
    # Only these explicitly defined reference series are eligible. No silent source switching.
    spot = next(
        (
            snapshot
            for provider_id in SPOT_PRIORITY
            if (snapshot := select_snapshot(session, SpotSnapshot, day, settings, provider_id=provider_id))
        ),
        None,
    )
    fx = select_fx(session, day, settings)
    fx_confirmed_at = fx_confirmation(session, fx, day, settings) if fx else None
    count = 0
    for product in session.scalars(select(GoldProduct).order_by(GoldProduct.id)):
        quote = select_snapshot(session, QuoteSnapshot, day, settings, product_id=product.id)
        if quote is None:
            continue
        row = session.scalar(
            select(DailyReferencePrice).where(
                DailyReferencePrice.product_id == product.id, DailyReferencePrice.business_date == day
            )
        )
        if row is None:
            row = DailyReferencePrice(product_id=product.id, business_date=day)
            session.add(row)
        row.quote_snapshot_id = quote.id
        row.spot_snapshot_id = spot.id if spot else None
        row.fx_snapshot_id = fx.id if fx else None
        row.fx_confirmed_at = fx_confirmed_at
        row.selection_method = (
            f"last_at_or_before_{settings.daily_close_hour:02d}:00_VN_max_lag_{settings.daily_max_lag_minutes}m"
            f"_fx_carry_{settings.fx_max_carry_days}d"
        )
        count += 1
    session.flush()
    return count
