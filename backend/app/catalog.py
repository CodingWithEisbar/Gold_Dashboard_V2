from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import DataSource, GoldProduct
from app.providers import vang_today, vcb_fx

SOURCES = [
    (vang_today.SOURCE_ID, "Vàng.Today", vang_today.SOURCE_URL),
    (vang_today.SPOT_SOURCE_ID, "Vàng.Today · XAU/USD", vang_today.SPOT_SOURCE_URL),
    ("sjc", "SJC", "https://www.sjc.com.vn/gia-vang-online"),
    ("doji", "DOJI", "https://banggia.doji.vn/gold-price"),
    ("investing-gold", "Investing.com · Gold Futures", "https://www.investing.com/commodities/gold"),
    ("pnj", "PNJ", "https://giavang.pnj.com.vn/"),
    ("btmh", "Bảo Tín Mạnh Hải", "https://baotinmanhhai.vn/bang-gia-vang"),
    ("metals-dev", "Metals.Dev", "https://www.metals.dev/docs"),
    ("manual-spot", "Spot nhập CSV", "https://www.metals.dev/docs"),
    (
        "manual-fx",
        "FX tham chiếu nhập CSV",
        "https://www.vietcombank.com.vn/vi-VN/KHCN/Cong-cu-tien-ich/Ty-gia",
    ),
    (vcb_fx.SOURCE_ID, "Vietcombank · USD/VND giá bán (bank_sell)", vcb_fx.SOURCE_URL),
]
PRODUCTS = [
    ("sjc-bar-listed", "sjc", "SJC_1L_10L_1KG", "SJC vàng miếng 1L, 10L, 1kg", "SJC_LISTED"),
    ("sjc-ring-listed", "sjc", "RING_9999_1C_2C_5C", "SJC nhẫn 99,99% loại 1, 2, 5 chỉ", "SJC_LISTED"),
    ("doji-sjc-listed", "doji", "SJC_BAR", "DOJI vàng miếng SJC", "DOJI_LISTED"),
    ("doji-ring-9999-listed", "doji", "RING_9999", "DOJI nhẫn Hưng Thịnh Vượng 9999", "DOJI_LISTED"),
    ("sjc-bar-1l-hcm", "sjc", "BAR_1_LUONG", "SJC vàng miếng 1 lượng", "HCM"),
    ("sjc-bar-1c-hcm", "sjc", "BAR_1_CHI", "SJC vàng miếng 1 chỉ", "HCM"),
    ("sjc-ring-9999-hcm", "sjc", "RING_9999", "SJC nhẫn 9999", "HCM"),
    ("pnj-ring-9999-hcm", "pnj", "RING_9999", "PNJ nhẫn 9999", "HCM"),
    (
        "btmh-kgb-24k-listed",
        "btmh",
        "KIM_GIA_BAO_24K",
        "BTMH Kim Gia Bảo 24K (giá niêm yết)",
        "BTMH_LISTED",
    ),
]


def seed_catalog(session: Session) -> None:
    """Metadata only. Never seed market observations."""
    for source_id, name, url in SOURCES:
        if session.get(DataSource, source_id) is None:
            source = DataSource(id=source_id, name=name, source_url=url)
            if source_id in {vang_today.SOURCE_ID, vang_today.SPOT_SOURCE_ID}:
                source.license_status = "public_api"
                source.license_note = "API công khai cho tích hợp ứng dụng · https://www.vang.today/vi/api"
            session.add(source)
    session.flush()
    catalog = [(*row, "0.9999") for row in PRODUCTS]
    catalog.extend((vang_today.product_id(code), vang_today.SOURCE_ID, code, name, location, purity)
                   for code, (name, _, location, purity) in vang_today.PRODUCTS.items())
    for product_id, provider_id, code, name, location, purity in catalog:
        if session.get(GoldProduct, product_id) is None:
            session.add(
                GoldProduct(
                    id=product_id,
                    provider_id=provider_id,
                    product_code=code,
                    name=name,
                    location=location,
                    purity=Decimal(purity) if purity else None,
                )
            )
    session.flush()
