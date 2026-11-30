import argparse

from sqlalchemy.orm import Session

from app.catalog import seed_catalog
from app.db import engine
from app.models import DataSource


def main():
    parser = argparse.ArgumentParser(description="Catalog metadata và xác nhận hợp đồng nguồn")
    parser.add_argument("--license-metals", action="store_true")
    parser.add_argument("--license-investing", action="store_true")
    parser.add_argument("--license-sjc", action="store_true")
    parser.add_argument("--license-doji", action="store_true")
    btmh = parser.add_mutually_exclusive_group()
    btmh.add_argument("--license-btmh", action="store_true")
    btmh.add_argument("--revoke-btmh", action="store_true")
    vcb = parser.add_mutually_exclusive_group()
    vcb.add_argument("--license-vcb-fx", action="store_true")
    vcb.add_argument("--revoke-vcb-fx", action="store_true")
    parser.add_argument("--license-note", default="")
    args = parser.parse_args()
    with Session(engine) as session:
        seed_catalog(session)
        approvals = {
            "metals-dev": args.license_metals, "btmh": args.license_btmh, "doji": args.license_doji,
            "sjc": args.license_sjc, "investing-gold": args.license_investing,
            "vcb-fx": args.license_vcb_fx,
        }
        if any(approvals.values()) and not 10 <= len(args.license_note) <= 1000:
            raise SystemExit("Cần --license-note mô tả quyền thu thập, lưu và hiển thị, không chứa API key")
        for source_id, selected in approvals.items():
            if selected:
                source = session.get(DataSource, source_id)
                source.license_status = "licensed"
                source.license_note = args.license_note
        if args.revoke_btmh:
            source = session.get(DataSource, "btmh")
            source.license_status = "unverified"
            source.license_note = "Đã thu hồi xác nhận; dừng thu thập tự động BTMH"
        if args.revoke_vcb_fx:
            source = session.get(DataSource, "vcb-fx")
            source.license_status = "unverified"
            source.license_note = "Đã thu hồi xác nhận; dừng thu thập tự động tỷ giá Vietcombank"
        session.commit()


if __name__ == "__main__":
    main()
