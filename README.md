# Discord-RPC-Android

Hiển thị Discord Rich Presence cho game Android chạy từ PC thông qua ADB (USB hoặc Wi-Fi / Wireless Debugging), hỗ trợ tự động nhận diện game mới và **nhận diện trạng thái sâu trong game** (Sảnh / Loading / Trong trận, Map, Chế độ Sự kiện, Số người trong team, Rank & Số sao) bằng Computer Vision + OCR hoàn toàn an toàn (chỉ đọc pixel màn hình, không đụng bộ nhớ game).

## Tính năng chính

- **Kết nối ADB linh hoạt (`core/adb_client.py`):** Hỗ trợ cả cáp USB, Wi-Fi `IP:5555` lẫn Android 11+ Wireless Debugging (`adb mdns services`). Đọc foreground app qua `topResumedActivity` / `ResumedActivity` (ổn định trên Android 13–17+ như Vivo OriginOS) và kiểm tra màn hình bật/tắt + % pin trong 1 lần gọi.
- **Tự động phát hiện game (`core/metadata_resolver.py`):** Kết hợp `games.json` (hot-reload), `adb shell dumpsys game` và Google Play Store để tự lấy tên + link icon HTTPS mà không cần upload từng ảnh lên Discord Developer Portal.
- **Chống reset giờ chơi (Grace Period):** Bỏ qua thông báo hệ thống / bàn phím / bong bóng chat / thanh Game Bar; nếu thoát ra ngoài trong thời gian ngắn (mặc định 45s) quay lại vẫn giữ nguyên bộ đếm giờ chơi.
- **Hiển thị đẹp trên Discord (`core/presence.py`):** Hỗ trợ `StatusDisplayType.DETAILS` để hiện thẳng tên game ngoài danh sách thành viên, tự động kết nối lại nếu Discord Desktop khởi động lại.
- **Detector chuyên sâu theo dòng game (`detectors/`):**
  - `PubgMobileDetector`: Dùng chung cho PUBG Mobile VN / Global / Flash / Beta — nhận diện Sảnh, Loading, Trong trận, Tên Map, Chế độ Sự kiện chủ đề và số người trong team (`1/4`–`4/4`).
  - `MobaDetector`: Dùng chung cho Liên Quân Mobile, Honor of Kings, Mobile Legends — nhận diện Sảnh chính / Chọn chế độ / Phòng chờ / Chọn tướng / Trong trận, Chế độ chơi, và tự động lưu cache **Rank + Số sao**.
  - `CodmDetector`: Dành cho Call of Duty: Mobile VN — nhận diện Sảnh chính / Chọn chế độ / Multiplayer / Battle Royale, Map (`Verdansk`, `Isolated`, `Blackout`...), `Đấu Hạng` và góc nhìn `FPP`/`TPP`.

## Cài đặt & Chạy nhanh bằng file `.exe`

1. Tải `Discord-RPC-Android.exe` tại mục **Releases** trên GitHub (hoặc tự build bằng `.\.venv\Scripts\python.exe build_exe.py`).
2. File `.exe` đã giữ sẵn `client_id` mặc định, bật chế độ **Cân bằng tối ưu CPU** (2 luồng OCR, `allow_spinning=0`, ưu tiên nền thấp, `scrcpy` ngầm 1 FPS) và tự tạo `config.json` cạnh `.exe` ở lần chạy đầu.
3. Trong tab **Cập nhật & App**, bạn có thể bấm **Cài vào Windows (Start Menu & Desktop)** để cài ứng dụng vào `%LOCALAPPDATA%\Programs\DiscordRPCAndroid` (có lối tắt Start Menu, Desktop, hiện trong **Windows Installed Apps**, bật **Khởi động cùng Windows** và **Cập nhật tự động 1 chạm** từ GitHub Releases).
4. Bật **USB Debugging** hoặc **Wireless Debugging (Gỡ lỗi không dây)** trên điện thoại Android, mở **Discord Desktop** trên PC và mở ứng dụng.

## Cài đặt từ mã nguồn Python

1. Tạo môi trường ảo và cài thư viện:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip.exe install -r requirements.txt
   ```
2. Sao chép `config.example.json` thành `config.json` (nếu chưa có) và điền `client_id` từ [Discord Developer Portal](https://discord.com/developers/applications) (hoặc đặt biến môi trường `DISCORD_CLIENT_ID`).
3. Bật **USB Debugging** (hoặc **Wireless Debugging**) trên điện thoại Android và mở sẵn **Discord Desktop** trên PC.

## Giao diện Desktop & Sử dụng

- **Mở giao diện Desktop (khuyên dùng):** Bấm đúp `Discord-RPC-Android.exe` (hoặc chạy `.\.venv\Scripts\python.exe main.py`). Giao diện hỗ trợ:
  - **Tổng quan:** Xem trước thẻ hoạt động Discord Rich Presence (ảnh icon game, trạng thái sâu trong trận, đồng hồ giờ chơi, pin & thiết bị) và công tắc bật nhanh Vision OCR / `scrcpy` ngầm.
  - **Danh sách Game:** Xem toàn bộ game nhận diện từ điện thoại + `games.json`, tìm kiếm và quét lại.
  - **Cài đặt:** Chỉnh Wi-Fi/USB ADB, `scrcpy` ngầm, tốc độ quét và hiển thị Discord trực quan rồi lưu thẳng vào `config.json`.
  - **Thu gọn xuống khay hệ thống (System Tray):** Đóng cửa sổ `[X]` sẽ thu xuống khay hệ thống để chạy nền gọn nhẹ.

Chế độ dòng lệnh (CLI):
```powershell
# Kiểm tra danh sách game đang cài trên điện thoại
.\.venv\Scripts\python.exe main.py --list-games

# Chạy Discord RPC trực tiếp trong terminal (không mở GUI)
.\.venv\Scripts\python.exe main.py --cli

# Chạy kèm cửa sổ scrcpy hiển thị lên màn hình
.\.venv\Scripts\python.exe main.py --scrcpy
```
- Nếu bạn đang mở sẵn **scrcpy** trên Windows, tool tự đọc khung hình từ cửa sổ `scrcpy` và fallback về `adb screencap` nếu cửa sổ bị thu nhỏ/tắt.
- Khi bật `"auto_launch": true` và `"hidden": true` trong `config.json` (`vision.scrcpy`), tool tự chạy `scrcpy` ngầm ngoài màn hình (chỉ khi vào game hỗ trợ Vision, không hiện cửa sổ/Taskbar) để quét trạng thái qua Wi-Fi nhanh hơn (~1–1.5 giây/chu kỳ) và tự tắt khi thoát game.
*(Vẫn có thể chạy `python wifi_rpc.py` để giữ tương thích cũ).*

## Đóng gói thành file `.exe`

```powershell
.\.venv\Scripts\python.exe build_exe.py
```
File thực thi độc lập sẽ được tạo tại `dist\Discord-RPC-Android.exe` (đã nhúng sẵn `profiles/`, `games.json` và 2 model RapidOCR ONNX nhẹ). Khi chạy, `Discord-RPC-Android.exe` ưu tiên đọc `config.json`, `cache/` và các file tùy biến (`games.json`, `profiles/`) nằm cùng thư mục với file `.exe`.

## Căn chỉnh vùng OCR (Calibrate) cho máy của bạn

Giao diện game có thể khác nhau tùy độ phân giải màn hình và mùa sự kiện. Khi vào game (ví dụ sảnh PUBG, màn Loading hoặc sảnh Đấu Hạng Liên Quân), bạn dùng `tools/calibrate_roi.py` để chụp ảnh thật và kéo chọn lại vùng crop cho chuẩn tuyệt đối:

```powershell
# 1. Chụp màn hình đang mở trên điện thoại vào captures/
.\.venv\Scripts\python.exe tools/calibrate_roi.py capture pubg_lobby

# 2. Kéo chọn vùng ROI cần đọc và tự lưu vào profiles/pubg_mobile.json
.\.venv\Scripts\python.exe tools/calibrate_roi.py roi captures/pubg_lobby.png pubg_mobile lobby_mode_card

# 3. Cắt ảnh template (nút Bắt đầu, huy hiệu Rank Liên Quân...)
.\.venv\Scripts\python.exe tools/calibrate_roi.py template captures/lq_rank.png assets/templates/lien_quan/ranks/Cao_Thu.png

# 4. Chạy thử OCR & kiểm tra kết quả ngay trên ảnh vừa chụp
.\.venv\Scripts\python.exe tools/calibrate_roi.py test captures/pubg_lobby.png pubg_mobile --detector pubg_mobile
```

## Tự thu thập chế độ mới khi lướt menu (`tools/learn_modes.py`)

Nếu bạn muốn thu thập hàng loạt chế độ của nhiều game (Liên Quân, PUBG, Honor of Kings, MLBB, CODM...) chỉ trong 1 vòng lướt tay:

```powershell
.\.venv\Scripts\python.exe tools/learn_modes.py
```

Tool chạy hoàn toàn thụ động (không tự bấm màn hình): bạn tự bấm chuyển qua các sảnh/chế độ, mỗi khi màn hình thay đổi tool sẽ tự chụp và xuất báo cáo `captures/discovered/report.json`.

## Chạy Unit Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
