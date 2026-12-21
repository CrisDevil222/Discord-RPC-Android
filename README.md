# Discord-RPC-Android (`v3.0.0` — Native Rust)

Ứng dụng hiển thị **Discord Rich Presence** trực tiếp cho các tựa game Android từ máy tính Windows thông qua cáp **USB** hoặc **Wi-Fi ADB** (hỗ trợ Gỡ lỗi không dây Android 11+). Phiên bản `v3.0.0` đã được viết lại hoàn toàn bằng **100% Native Rust (`rust_app/`)** thành một file `.exe` độc lập chỉ **~24 MB** (nhẹ hơn **> 77%** so với bản Python ~105 MB cũ), mở lên tức thì dưới `0.1 giây`, giữ nguyên **nhận diện chuyên sâu 8 giai đoạn PUBG Mobile bằng AI OCR** và tương thích hoàn toàn với **Discord Phoenix (bản Rust mới)** lẫn Discord truyền thống.

## Tính năng nổi bật

- **Nhân thực thi 100% Native Rust (`rust_app/`):**
  - Đóng gói gọn trong 1 file `Discord-RPC-Android.exe` duy nhất (~24 MB), không cần cài Python, khởi động tức thì và đã nhúng sẵn 2 model PaddleOCR ONNX nén + `onnxruntime.dll`.
  - Kết nối trực tiếp Named Pipe song công Win32 (`\\.\pipe\discord-ipc-*`), hoạt động mượt trên cả **Discord Phoenix (Rust)** và Discord Electron, tự động đưa tên game lên dòng tiêu đề in đậm (`Đang chơi <Tên Game>`) kèm ảnh bìa chính thức từ Google Play.
- **Nhận diện chuyên sâu 8 giai đoạn PUBG Mobile (`rust_app/src/ocr.rs`, `rust_app/src/pubg_detector.rs`):**
  - Sử dụng `PP-OCRv6_det_tiny.onnx` + `latin_PP-OCRv5_rec_mobile.onnx` qua ONNX Runtime (`ort`), đọc được cả giao diện game tiếng Việt lẫn tiếng Anh trên PUBG Mobile VN / Global / KR / TW / BGMI.
  - Tự động nhận diện **Đang vào game → Sảnh chờ → Đang chọn chế độ → Đảo chờ → Đang nhảy dù → Trong trận → Kết quả trận đấu (`#N`) → Quay về sảnh**, kèm Chế độ chơi, Bản đồ, Sự kiện chủ đề, Xếp hạng / Không xếp hạng, Quân số đội (`2/4`) và Góc nhìn (`TPP`/`FPP`).
- **Chế độ siêu nhẹ cho mọi tựa game Android khác:**
  - Các game khác (Garena Liên Quân Mobile, Vương Giả Vinh Diệu, Mobile Legends, Call of Duty: Mobile, Zenless Zone Zero, cùng mọi game tự nhận diện từ Google Play) hiển thị trạng thái `Đang chơi` / `Playing` kèm icon chuẩn mà không tốn tài nguyên OCR hay `scrcpy`.
- **Giao diện Desktop 5 Tab song ngữ (`egui`) & Tích hợp sâu Windows:**
  - Chuyển đổi tức thì giữa **Tiếng Việt** và **English** ngay trên thanh bên (hỗ trợ đầy đủ dấu tiếng Việt sắc nét với font hệ thống `Segoe UI`).
  - Chạy `scrcpy` ẩn ngoài màn hình (`1 FPS`, `960px`, ưu tiên CPU thấp `BELOW_NORMAL_PRIORITY_CLASS`) và chụp khung hình trực tiếp qua Win32 GDI `PrintWindow` để không làm giật lag máy tính.
  - Hỗ trợ thu nhỏ xuống **Khay hệ thống (System Tray)**, khóa chống mở trùng nhiều cửa sổ, cài đặt 1 chạm vào Windows (`%LOCALAPPDATA%\Programs\DiscordRPCAndroid`, tự tạo shortcut Start Menu & Desktop), **Khởi động cùng Windows** và **Tự động cập nhật từ GitHub Releases**.

## Hướng dẫn sử dụng nhanh (`.exe`)

1. Tải **`Discord-RPC-Android.exe`** tại mục **Releases** trên GitHub (hoặc tự đóng gói bằng lệnh `.\.venv\Scripts\python.exe build_exe.py`).
2. Bật **Gỡ lỗi USB (USB Debugging)** hoặc **Gỡ lỗi không dây (Wireless Debugging)** trên điện thoại Android và mở sẵn **Discord Desktop** trên máy tính.
3. Mở `Discord-RPC-Android.exe`. Có thể chuyển sang **Tiếng Việt** ở góc dưới bên trái, vào mục **Cập nhật & Ứng dụng** bấm **Cài đặt vào Windows** để tạo lối tắt ngoài Desktop/Start Menu, và bật **Khởi động cùng Windows** trong phần **Cài đặt** nếu muốn.

Các tham số dòng lệnh (CLI) hỗ trợ sẵn:
```powershell
.\dist\Discord-RPC-Android.exe --cli           # Chạy chế độ dòng lệnh (không mở giao diện)
.\dist\Discord-RPC-Android.exe --minimized     # Khởi động ẩn dưới khay hệ thống (System Tray)
.\dist\Discord-RPC-Android.exe --list-games    # Liệt kê danh sách game Android phát hiện được
.\dist\Discord-RPC-Android.exe --once          # Chạy kiểm tra và cập nhật RPC đúng 1 nhịp
.\dist\Discord-RPC-Android.exe --check-update  # Kiểm tra bản cập nhật mới trên GitHub Releases
.\dist\Discord-RPC-Android.exe --install       # Cài đặt vào Windows và tạo shortcut
.\dist\Discord-RPC-Android.exe --uninstall     # Gỡ cài đặt khỏi Windows
.\dist\Discord-RPC-Android.exe --version       # Xem phiên bản hiện tại
```

## Tự biên dịch bản Native Rust từ mã nguồn

Script `build_exe.py` sẽ tự động chuẩn bị 2 model ONNX (`PP-OCRv6_det_tiny.onnx`, `latin_PP-OCRv5_rec_mobile.onnx`) cùng `onnxruntime.dll` vào `rust_app/embedded/` và gọi `cargo build --release`:

```powershell
# Chạy kiểm thử đơn vị + kiểm thử thực tế pipeline ONNX OCR
cd rust_app
cargo test

# Đóng gói file thực thi tối ưu LTO -> dist/Discord-RPC-Android.exe
cd ..
.\.venv\Scripts\python.exe build_exe.py
```

## Ứng dụng Android độc lập trên điện thoại (`android_app/` — Không cần PC)

Đi kèm trong mục **Releases** còn có bản Android độc lập **`Discord-RPC-Mobile.apk`** viết bằng Kotlin, cho phép phát Discord Rich Presence trực tiếp ngay trên điện thoại khi không ngồi máy tính:
- Tích hợp sẵn màn hình đăng nhập tài khoản Discord ngay trong app.
- Phát hiện game đang chơi siêu nhẹ qua `UsageStatsManager` + tự lấy ảnh icon game từ Google Play.
- Tùy chọn bật OCR nhận diện 8 giai đoạn PUBG Mobile ngay trên điện thoại bằng Google ML Kit + `MediaProjection` (mặc định tắt để tiết kiệm pin).
- Tự build APK từ mã nguồn:
  ```powershell
  cd android_app
  gradle assembleRelease
  ```
