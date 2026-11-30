"""USD/VND posted sell rate from the Vietcombank website exchange-rate table.

The value stored is VCB's *sell* rate (VND paid for 1 USD), convention ``bank_sell``.
It is not a central-bank or mid-market reference rate and is never labelled ``reference_mid``.
"""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.config import Settings
from app.providers.base import Observation
from app.providers.safe_http import VCB_HOST, VCB_PATH, SourceUnavailable, fetch_vcb_fx

SOURCE_ID = "vcb-fx"
SOURCE_URL = f"https://{VCB_HOST}{VCB_PATH}"
CONVENTION = "bank_sell"
VN = ZoneInfo("Asia/Ho_Chi_Minh")
VN_OFFSET = timedelta(hours=7)
# Plain decimal strings only: no thousands separators, signs, exponents or NaN.
RATE = re.compile(r"^[0-9]{1,9}(\.[0-9]{1,8})?$")
# Guards against a silent change of scale (e.g. thousand VND); not a market-validity check.
MIN_RATE, MAX_RATE = Decimal("1000"), Decimal("1000000")
MAX_AGE = timedelta(days=7)


def _rate(row: dict, field: str) -> Decimal:
    value = row[field]
    if not isinstance(value, str) or not RATE.fullmatch(value):
        raise ValueError(field)
    rate = Decimal(value)
    if not MIN_RATE <= rate <= MAX_RATE:
        raise ValueError(field)
    return rate


def parse_rates(raw: bytes, *, now: datetime) -> Observation:
    try:
        body = json.loads(
            raw,
            parse_float=Decimal,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError("nonfinite")),
        )
        if not isinstance(body, dict) or not isinstance(body["Data"], list):
            raise ValueError("schema")
        updated = body["UpdatedDate"]
        if not isinstance(updated, str):
            raise ValueError("updated")
        observed = datetime.fromisoformat(updated)
        # Provenance must carry Vietnam local time explicitly; never assume a naive timestamp.
        if observed.utcoffset() != VN_OFFSET:
            raise ValueError("offset")
        rows = [row for row in body["Data"] if isinstance(row, dict) and row.get("currencyCode") == "USD"]
        if len(rows) != 1:
            raise ValueError("usd")
        cash, transfer, sell = (_rate(rows[0], field) for field in ("cash", "transfer", "sell"))
        # A posted table always buys below what it sells; anything else signals a field swap.
        if not cash <= transfer <= sell:
            raise ValueError("ordering")
    except (KeyError, TypeError, ValueError, OverflowError, ArithmeticError):
        raise SourceUnavailable("provider_schema_changed") from None
    if observed > now + timedelta(minutes=5):
        raise SourceUnavailable("provider_timestamp_in_future")
    if now - observed > MAX_AGE:
        raise SourceUnavailable("provider_stale")
    fingerprint = f"VCB|USD|{observed.isoformat()}|{sell.normalize()}|VND/USD|{CONVENTION}"
    return Observation(
        kind="fx",
        provider_id=SOURCE_ID,
        provider_timestamp=observed,
        value=sell,
        unit="VND/USD",
        reference_type="official",
        convention=CONVENTION,
        raw_payload_hash=hashlib.sha256(fingerprint.encode()).hexdigest(),
    )


class VcbFxProvider:
    provider_id = SOURCE_ID

    def __init__(self, settings: Settings):
        self.settings = settings

    def fetch(self) -> list[Observation]:
        if not self.settings.fx_vcb_enabled:
            raise SourceUnavailable("source_disabled")
        if not self.settings.fx_vcb_license_confirmed:
            raise SourceUnavailable("data_rights_not_confirmed")
        now = datetime.now(UTC)
        raw = fetch_vcb_fx(
            self.settings.request_timeout_seconds,
            self.settings.source_allowlist,
            now.astimezone(VN).date(),
        )
        return [parse_rates(raw, now=now)]
