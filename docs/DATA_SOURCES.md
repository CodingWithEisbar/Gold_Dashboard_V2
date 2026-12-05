# Nguồn và quyền dữ liệu

Worker local dùng Vàng.Today cho giá vàng trong nước và giá thế giới XAU/USD. Các mục thu thập trực tiếp bên dưới ghi lại cấu hình trước khi chuyển nguồn.

Khảo sát ban đầu **06/11/2026, Asia/Ho_Chi_Minh**; bổ sung Bảo Tín Mạnh Hải **08/11/2026**. Khả năng xem trang không phải quyền thu thập/lưu/tái phân phối. robots.txt không phải giấy phép.

| Nguồn | Live API | Historical API | CSV | Trạng thái |
|---|---|---|---|---|
| Vàng.Today | API JSON công khai cho 11 mã trong nước, VND/lượng | API có truy vấn lịch sử, worker chỉ đọc giá hiện tại | Có | Nguồn tự động trong nước và XAU/USD (USD/ounce troy), [tài liệu tích hợp](https://www.vang.today/vi/api) |
| SJC | Bảng công khai qua Firefox, hai nhóm sản phẩm theo VND/lượng | Chưa xác minh | Có | Adapter local theo giờ, chờ xác nhận quyền |
| DOJI | Bảng hiển thị bằng JavaScript, mua/bán nghìn VND/chỉ | Chưa xác minh | Có | Adapter local theo giờ, ghi giờ đọc bảng; chờ xác nhận quyền |
| Investing.com Gold Futures | Bảng theo hợp đồng GC, USD/troy oz | Chưa tích hợp backfill | Có, kèm mã hợp đồng | Adapter local theo giờ, chờ quyền bằng văn bản |
| PNJ | Trang JS công khai; chưa xác minh API được cấp phép | Chưa xác minh | Có, nếu được quyền | BLOCKED tự động |
| Vietcombank USD/VND (`vcb-fx`) | JSON website `www.vietcombank.com.vn/api/exchangerates?date=`, mua tiền mặt/chuyển khoản/bán, VND/USD, `UpdatedDate` +07:00 | Cùng endpoint theo ngày, chưa tích hợp backfill | Có, phải ghi đúng convention | Adapter giá **bán** (`bank_sell`), tắt mặc định; cần xác nhận quyền + catalog |
| Metals.Dev spot | Adapter endpoint được tài liệu hóa, tắt mặc định | Timeseries có tài liệu, chưa tích hợp backfill | Có | Cần subscription, key và xác nhận quyền |
| FX reference_mid | Chưa chọn API có contract/đơn vị đã kiểm chứng | Chưa xác minh | Có | manual-fx, ưu tiên trước `vcb-fx` khi cùng ngày |

Premium chỉ tính cho sản phẩm có purity 0.9999. Với Vàng.Today, gồm SJC 9999 (`SJL1L10`), Nhẫn SJC (`SJ9999`), Bảo Tín 9999 (`BT9999NTT`) và các mã vàng miếng SJC: `BTSJC`, `VNGSJC`, `VIETTINMSJC`, `DOHNL`, `DOHCML`. Hai mã DOJI chỉ được feed gọi là "DOJI Hà Nội/HCM"; chủ dự án xác nhận là giá vàng miếng SJC (06/12/2026). Nữ trang DOJI, PNJ Hà Nội và PNJ 24K giữ purity chưa xác định, không có premium. Migration `d307sjcpurity` cập nhật DB đã có, vì `seed_catalog` chỉ thêm sản phẩm mới.
| GiaVangVietNam.com | Có hướng dẫn widget; chưa xác minh API JSON được cấp phép | Có trang biểu đồ, chưa có historical API được xác minh | Chỉ khi có quyền | Chưa bật ingestion; [khảo sát chi tiết](SOURCE_RESEARCH_GIAVANGVIETNAM.md) |
| Bảo Tín Mạnh Hải | Adapter HTTP HTML Kim Gia Bảo 24K đã triển khai, tắt mặc định; chưa có xác nhận quyền của operator | Có biểu đồ/nhãn Export Excel, chưa xác minh tải và quyền backfill | Có, catalog BTMH riêng; yêu cầu quyền và chuẩn hóa đúng | Cần xác nhận quyền/đơn vị/timezone; [job VPS](BTMH_VPS_JOB.md), [khảo sát](SOURCE_RESEARCH_BAOTINMANHHAI.md) |

SJC [giá niêm yết](https://www.sjc.com.vn/gia-vang-online), PNJ [trang giá](https://giavang.pnj.com.vn/) truy cập được; PNJ chỉ trả shell JS qua công cụ đọc. Thử đọc robots tại ba host qua web tool không thành công. Không suy ra “được phép” hoặc “bị cấm” từ lỗi này. Không thử endpoint ẩn, CAPTCHA hoặc bot bypass. Các nguồn tự động cần xác nhận quyền trong catalog. Cấu hình local và quy tắc thời gian được mô tả ở [README](../README.md#giá-vàng-theo-giờ-trên-local).

Vietcombank [trang tỷ giá](https://www.vietcombank.com.vn/vi-VN/KHCN/Cong-cu-tien-ich/Ty-gia) phân biệt mua tiền mặt, chuyển khoản, bán. CSV `manual-fx` chỉ nhận **reference_mid**. Tỷ giá bán VCB được lưu thành series riêng `vcb-fx` với convention **`bank_sell`** (migration `d305fxconv`); không bao giờ đổi tên thành mid. Model chặn `bank_sell` ở nguồn khác và chặn `vcb-fx` ghi convention khác.

## Tỷ giá USD/VND tự động · Vietcombank (`vcb-fx`)

Khảo sát **01/12/2026**: `GET https://www.vietcombank.com.vn/api/exchangerates?date=YYYY-MM-DD` trả JSON `{Date, UpdatedDate, Data:[{currencyCode, cash, transfer, sell}]}`; số là chuỗi thập phân không dấu phân cách, `UpdatedDate` có offset `+07:00`. Không cần key. robots.txt `Allow: /`, nhưng đây là API nội bộ của website, **không có tài liệu hay điều khoản API công bố**; feed XML cũ của VCB ghi chú tối đa 1 request/5 phút. robots.txt không phải giấy phép: operator phải tự xác nhận quyền lưu/hiển thị.

- Giá trị lưu: trường `sell` của USD = số VND trả để mua 1 USD từ VCB. Không phải tỷ giá trung tâm NHNN hay mid-market. `cash`/`transfer` chỉ dùng để kiểm tra thứ tự cash ≤ transfer ≤ sell.
- `provider_timestamp` = `UpdatedDate` (bắt buộc +07:00). Worker gửi `date` = ngày hiện tại giờ Việt Nam. Hash = SHA-256 của `VCB|USD|UpdatedDate|sell|VND/USD|bank_sell`; cùng `UpdatedDate` và giá thì là duplicate, không tạo bản ghi mới.
- Từ chối: schema đổi, số có dấu phẩy/âm/NaN/exponent, ngoài 1.000–1.000.000 VND/USD (đổi scale), thiếu/trùng USD, timestamp naive hoặc khác +07:00 (`provider_schema_changed`); timestamp tương lai (`provider_timestamp_in_future`); cũ hơn 7 ngày (`provider_stale`). Biến động >20% bị quarantine như các series khác.
- Chọn FX cho giá chốt ngày: snapshot FX hợp lệ **cuối cùng có giờ ≤ 18:00 cùng business_date**, không giới hạn 120 phút (tỷ giá niêm yết có hiệu lực tới lần cập nhật sau). Thứ tự cùng ngày: `manual-fx/reference_mid` rồi `vcb-fx/bank_sell`.
- Ngày không có cập nhật (thường Chủ nhật): dùng tỷ giá hợp lệ **gần nhất** của tối đa `FX_MAX_CARRY_DAYS` ngày trước (mặc định 7, `0` = chỉ cùng ngày). API trả `fx.rate_date` và `fx.carried_forward: true`. Tỷ giá công bố sau 18:00 không bao giờ được dùng cho ngày đó. Chỉ FX được lùi ngày; giá vàng và spot vẫn phải cùng ngày.
- Độ lệch giờ: mỗi lần worker hỏi VCB thành công là một lần xác nhận tỷ giá còn hiệu lực. `fx.confirmed_at` = lần xác nhận gần nhất trong khoảng từ `UpdatedDate` tới 18:00 của ngày chốt; `timestamp_skew_seconds` dùng thời điểm này (hoặc `UpdatedDate` nếu chưa có lần xác nhận). `fx.observed_at` vẫn là `UpdatedDate` gốc của VCB. Không tạo bản ghi tỷ giá trùng; lần import CSV không được tính là xác nhận. Chênh giờ >30 phút với giá vàng/spot thì premium là `indicative_daily`.
- Chưa xác minh: `UpdatedDate` trong ngày có phản ánh giờ cập nhật thật hay không (khi tra ngày cũ VCB trả 23:00). Theo dõi `fx.observed_at` sau khi bật; nếu VCB đóng dấu giờ sau 18:00 cho ngày hiện tại, job báo `provider_timestamp_in_future` và không ghi số.

Bật sau khi đã xác nhận quyền:

```bash
docker compose exec worker python -m app.jobs.catalog --license-vcb-fx --license-note "Xác nhận quyền lưu/hiển thị tỷ giá bán USD Vietcombank cho dashboard nội bộ"
```

Đặt `FX_VCB_ENABLED=true`, `FX_VCB_LICENSE_CONFIRMED=true`, thêm `www.vietcombank.com.vn` vào `SOURCE_ALLOWLIST`, redeploy worker. Thu hồi: `--revoke-vcb-fx` và đặt lại hai biến `false`. Spot cho premium theo thứ tự `manual-spot`, `metals-dev`, `vang-today-xauusd`.

[Metals.Dev docs](https://www.metals.dev/docs) mô tả endpoint spot với USD/toz, price và timestamp. Adapter chỉ đọc spot gold, kiểm tra currency/unit/metal/schema, giữ Decimal và hash. [Terms](https://www.metals.dev/policy/terms) cho phép hiển thị rates trên website khi subscription còn hiệu lực, hạn chế bán lại/tạo API cạnh tranh. Người vận hành phải xác nhận quyền lưu dài hạn và việc API dashboard có phù hợp hợp đồng; không tự hiểu một API key là quyền sử dụng vô hạn.

[Pricing](https://www.metals.dev/pricing) có Bronze 2.000 requests/tháng, 4,99 USD/tháng tại lúc đọc; docs nói các endpoint được mở ở các gói và timeseries giới hạn 30 ngày/request. Đây là thông tin khảo sát, không đăng ký hoặc thanh toán. Chưa có key nên chưa xác minh entitlement/response/quota thực tế. Ví dụ FX trong docs có giá trị VND gây mơ hồ về scale/direction; không tích hợp FX tự động bằng cách suy đoán hoặc nghịch đảo.

Để bật spot sau khi có quyền:

```bash
docker compose exec worker python -m app.jobs.catalog --license-metals --license-note "Hợp đồng tham chiếu nội bộ; quyền lưu/hiển thị và kỳ hạn đã được xác minh"
```

Đặt `XAU_API_KEY` và `METALS_LICENSE_CONFIRMED=true` qua Secrets Provider của Dokploy, redeploy worker. Cần cả catalog approval và biến cấu hình; API reader không chứa key.

CSV UTF-8 header chính xác:

```csv
kind,provider_id,product_id,provider_timestamp,bid,ask,value,unit,reference_type
```

Không có ví dụ giá thật được tự điền. `gold`: bid/ask, product và unit VND/luong; `spot`: value USD/troy_oz, source manual-spot; `fx`: value VND/USD, source manual-fx, convention reference_mid. Timestamp bắt buộc có offset. Tiền dùng chuỗi số không dấu phân cách, tối đa 8 số lẻ. Giới hạn 2MiB/10.000 rows, import root chống traversal/symlink thoát root; toàn bộ batch atomic. `--confirm-data-rights` là xác nhận của operator về quyền lưu và hiển thị. Provenance nguồn gốc/chứng từ nên lưu ngoài repo trước khi nhập; URL catalog không chứng minh một CSV đã được nhà cung cấp xác nhận.

Không seed quotes, không backfill bằng nội suy. Lịch sử bắt đầu từ observation/import thật đầu tiên. Sample chỉ nằm trong sample-data, luôn gắn nhãn và bị chặn ở production; readiness cũng fail nếu production database chứa sample.
