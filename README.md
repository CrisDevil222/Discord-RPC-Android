# Discord RPC Android (`v3.0.0`)

**Discord RPC Android** là ứng dụng giúp hiển thị trạng thái **Đang chơi game Android (Discord Rich Presence)** trực tiếp lên hồ sơ Discord của bạn theo thời gian thực — kèm **tên game in đậm, ảnh icon chính thức từ Google Play, bộ đếm thời gian chơi** và đặc biệt là **nhận diện chi tiết từng giai đoạn trận đấu cho PUBG Mobile**.

Dự án cung cấp **2 phiên bản** để bạn lựa chọn tùy nhu cầu:
- 💻 **Bản Máy Tính Windows (`Discord-RPC-Android.exe` — ~24 MB):** Viết hoàn toàn bằng **Native Rust**, mở lên tức thì, không gây giật lag máy, kết nối với điện thoại qua cáp **USB** hoặc **Wi-Fi (Gỡ lỗi không dây)** mà không cần cài thêm app lên điện thoại.
- 📱 **Bản Điện Thoại Độc Lập (`Discord-RPC-Mobile.apk`):** Cài trực tiếp lên máy Android để hiển thị trạng thái chơi game lên Discord mọi lúc mọi nơi **ngay cả khi không mở máy tính**.

---

## ✨ Tính năng chính

### 1. Hiển thị Discord Rich Presence đẹp & chuẩn như game PC
- Tự động đưa **tên tựa game lên dòng tiêu đề chính** (`Đang chơi PUBG Mobile VN`, `Đang chơi Garena Liên Quân Mobile`,...) thay vì hiển thị tên chung chung.
- Tự động tải **ảnh biểu tượng (icon) độ phân giải cao** của từng game trực tiếp từ Google Play Store.
- Hiển thị bộ đếm thời gian chơi liên tục; giữ nguyên phiên chơi trong 45 giây nếu bạn tạm vuốt ra ngoài trả lời tin nhắn rồi quay lại game.
- Tương thích hoàn toàn với cả **Discord Phoenix (phiên bản Discord Rust thế hệ mới)** lẫn Discord Desktop truyền thống.

### 2. Nhận diện chuyên sâu 8 giai đoạn cho PUBG Mobile (AI Vision OCR)
Hỗ trợ PUBG Mobile VN, Global, Flash và BETA (đọc được cả giao diện game **Tiếng Việt** lẫn **Tiếng Anh**):
- **8 trạng thái theo thời gian thực:** `Đang vào game` → `Ở sảnh chờ` → `Đang chọn chế độ` → `Đảo chờ` → `Đang nhảy dù` → `Trong trận` → `Kết quả trận đấu (Top #N)` → `Quay về sảnh`.
- **Chi tiết trận đấu:** Tự nhận diện **Chế độ chơi** (Cổ điển, Arena, Payload, Metro Royale, WOW...), **Bản đồ** (Erangel, Miramar, Sanhok, Livik, Vikendi, Karakin, Nusa, Rondo), **Chế độ sự kiện chủ đề**, **Xếp hạng / Không xếp hạng**, **Quân số đội** (`Squad 2/4`, `Duo`, `Solo`) và **Góc nhìn** (`TPP` / `FPP`).
  - *Ví dụ hiển thị:* `Trong trận • Cổ Điển - Rondo - Xếp Hạng • Squad 3/4 • TPP`

### 3. Tự động nhận diện mọi tựa game Android khác (Chế độ siêu nhẹ)
- Hỗ trợ sẵn và tự động phát hiện các game trên máy như **Garena Liên Quân Mobile, Vương Giả Vinh Diệu (Honor of Kings), Mobile Legends: Bang Bang, Call of Duty: Mobile, Zenless Zone Zero, Crossfire: Legends**, cùng bất kỳ tựa game nào tải từ Google Play.
- Với các game này, ứng dụng tự tắt bộ nhận diện hình ảnh OCR để **gần như không tiêu tốn CPU hay pin điện thoại**.

### 4. Giao diện Tiếng Việt trực quan & tiện ích hệ thống
- **Giao diện 5 mục rõ ràng**, chuyển đổi tức thì giữa **Tiếng Việt** và **English** chỉ với 1 cú nhấp chuột.
- **3 chế độ hiệu năng CPU:** `Tiết kiệm (Eco)`, `Cân bằng (Balanced - mặc định)` và `Nhanh (Fast)`, tự động chạy ở mức ưu tiên nền để không ảnh hưởng FPS khi bạn vừa dùng máy tính vừa chơi game.
- Hỗ trợ **Cài đặt vào Windows 1 chạm** (tạo lối tắt ngoài Màn hình chính & Start Menu), **Thu nhỏ xuống Khay hệ thống (System Tray)**, **Tự khởi động cùng Windows** và **Tự động kiểm tra / cập nhật phiên bản mới** ngay trong ứng dụng.

---

## 📖 Hướng dẫn sử dụng — Bản Máy Tính Windows (`Discord-RPC-Android.exe`)

### Bước 1: Chuẩn bị
1. Vào mục [**Releases**](https://github.com/CrisDevil222/Discord-RPC-Android/releases) tải file **`Discord-RPC-Android.exe`** về máy tính.
2. Đảm bảo máy tính đã mở sẵn ứng dụng **Discord** (và đã bật mục *Activity Privacy → Share your detected activities with others* trong Cài đặt Discord).
3. Máy tính cần có công cụ **`adb.exe`** (Android Platform Tools) và tùy chọn **`scrcpy.exe`** (nếu muốn chụp màn hình ẩn siêu nhanh cho PUBG Mobile):
   - Có thể đặt thư mục `platform-tools` / `scrcpy` trong máy hoặc trỏ đường dẫn trực tiếp ngay trong mục **Cài đặt** của ứng dụng.

### Bước 2: Bật Gỡ lỗi trên điện thoại & Kết nối với PC

Trước tiên, bật **Tùy chọn nhà phát triển** trên điện thoại Android: vào **Cài đặt → Giới thiệu về điện thoại → chạm 7 lần vào Số bản dựng (Build number)**. Sau đó chọn **1 trong 2 cách kết nối** dưới đây:

#### Cách A: Kết nối bằng cáp USB (Đơn giản & ổn định nhất)
1. Trên điện thoại, vào **Cài đặt → Tùy chọn nhà phát triển → bật Gỡ lỗi USB (USB Debugging)**.
2. Cắm cáp USB nối điện thoại với máy tính.
3. Trên màn hình điện thoại hiện thông báo *"Cho phép gỡ lỗi USB?"*, tích chọn **Luôn cho phép từ máy tính này** rồi bấm **Cho phép (Allow)**.

#### Cách B: Kết nối Không dây qua Wi-Fi (Android 11 trở lên — Không cần cắm dây)
1. Đảm bảo điện thoại và máy tính kết nối **cùng một mạng Wi-Fi**.
2. Trên điện thoại, vào **Cài đặt → Tùy chọn nhà phát triển → bật Gỡ lỗi không dây (Wireless debugging)** rồi bấm vào dòng chữ *Gỡ lỗi không dây*.
3. *(Chỉ cần ghép nối lần đầu)* Chọn **Ghép nối thiết bị bằng mã ghép nối**, màn hình sẽ hiện `Địa chỉ IP & Cổng` (ví dụ `192.168.100.71:46001`) kèm **Mã ghép nối 6 số**. Mở PowerShell / CMD trên máy tính và chạy:
   ```powershell
   adb pair 192.168.100.71:46001 123456
   ```
   *(Thay IP, cổng và 6 số bằng thông tin trên màn hình điện thoại).*
4. Sau khi ghép nối một lần, từ những lần sau ứng dụng sẽ **tự động dò tìm thiết bị qua mạng Wi-Fi (mDNS)** hoặc bạn chỉ cần điền IP điện thoại vào mục **Cài đặt** của ứng dụng.

### Bước 3: Mở ứng dụng & Sử dụng
1. Chạy file **`Discord-RPC-Android.exe`**.
2. Ở góc dưới bên trái, chọn ngôn ngữ **`Tiếng Việt`** (hoặc `English`).
3. Ứng dụng sẽ tự động kết nối với điện thoại và Discord (góc trái bên dưới hiện chấm xanh **Điện thoại & Discord: Đã kết nối**). Chỉ cần mở bất kỳ game nào trên điện thoại là trạng thái sẽ tự động hiện lên Discord!

**Chức năng của 5 tab trong ứng dụng:**
- **Tổng quan (`Overview`):** Xem trước thẻ Discord Rich Presence trực tiếp, trạng thái kết nối ADB, game đang mở, bật/tắt nhanh nhận diện PUBG Vision, `scrcpy` ẩn và chọn mức CPU.
- **Trò chơi (`Games`):** Xem danh sách toàn bộ game đã cấu hình và các game phát hiện được trên điện thoại của bạn (bấm *Quét lại* để làm mới).
- **Cài đặt (`Settings`):** Chỉnh chế độ kết nối (`auto` / `wifi` / `usb`), IP điện thoại, đường dẫn `adb.exe` & `scrcpy.exe`, thời gian quét, bật *Khởi động cùng Windows* hoặc *Khởi động thu nhỏ dưới khay hệ thống*, rồi bấm **Lưu & Áp dụng**.
- **Cập nhật & Ứng dụng (`Updates & App`):**
  - Bấm **Cài đặt vào Windows** để chép ứng dụng vào hệ thống và tự tạo biểu tượng ngoài **Màn hình chính (Desktop)** lẫn **Start Menu**.
  - Bấm **Kiểm tra cập nhật** → **Tải & Cài đặt bản mới** mỗi khi có phiên bản mới trên GitHub.
- **Nhật ký (`Logs`):** Theo dõi chi tiết lịch sử kết nối và nhận diện trạng thái game.

> 💡 **Mẹo:** Bấm nút **Ẩn xuống khay** (hoặc dấu `X` đóng cửa sổ khi RPC đang chạy) để ứng dụng chạy ngầm gọn dưới góc phải thanh Taskbar cạnh đồng hồ Windows. Nhấp chuột phải vào biểu tượng ở khay hệ thống để Mở lại, Tạm dừng RPC hoặc Thoát hẳn.

---

## 📱 Hướng dẫn sử dụng — Bản Điện Thoại Độc Lập (`Discord-RPC-Mobile.apk`)

Dành cho lúc bạn mang điện thoại ra ngoài và không bật máy tính:

1. Tải file **`Discord-RPC-Mobile.apk`** từ mục [**Releases**](https://github.com/CrisDevil222/Discord-RPC-Android/releases) về điện thoại Android và cài đặt.
2. Mở ứng dụng **Discord RPC Mobile**:
   - Bấm **Cấp quyền Truy cập dữ liệu sử dụng (Usage Access)** → tìm *Discord RPC Mobile* trong danh sách cài đặt hệ thống và gạt bật (giúp ứng dụng biết bạn đang mở game nào).
   - Cho phép quyền **Thông báo** để dịch vụ chạy nền ổn định không bị hệ thống tắt.
3. Bấm **Đăng nhập Discord** ngay trong ứng dụng và đăng nhập tài khoản Discord của bạn.
4. *(Tùy chọn)* Nếu muốn nhận diện sâu bản đồ/chế độ PUBG Mobile ngay trên điện thoại, bật công tắc **PUBG Mobile OCR** và cấp quyền chụp màn hình khi được hỏi (mặc định tắt để tối ưu pin và độ mượt).
5. Bấm **Bắt đầu RPC**, sau đó mở game và trải nghiệm!

---

## 🎮 Thêm hoặc đổi tên game thủ công (`games.json`)

Ứng dụng đã tự động nhận diện game cài từ Google Play. Tuy nhiên, nếu bạn chơi bản APK ngoài cửa hàng hoặc muốn đặt tên hiển thị riêng, hãy mở thư mục cấu hình (bấm nút **Mở thư mục cấu hình** trong tab *Cập nhật & Ứng dụng*) và thêm package game vào file `games.json`:

```json
{
  "com.ten.package.game": {
    "name": "Tên Game Muốn Hiển Thị",
    "detector": "generic",
    "image": "",
    "play_store_id": "com.ten.package.game"
  }
}
```
*(Ứng dụng sẽ tự nạp lại `games.json` ngay lập tức mà không cần khởi động lại).*

---

## ❓ Xử lý các lỗi thường gặp

- **Ứng dụng báo "Chưa kết nối điện thoại":**
  - Kiểm tra xem đã bật *Gỡ lỗi USB* / *Gỡ lỗi không dây* chưa và điện thoại đã bấm *Cho phép* hộp thoại xác nhận ADB chưa.
  - Nếu dùng cáp USB, hãy chắc chắn cáp có truyền dữ liệu (không phải cáp chỉ sạc).
- **Ứng dụng báo đã kết nối Discord nhưng hồ sơ chưa hiện "Đang chơi":**
  - Mở **Discord → Cài đặt người dùng (User Settings) → Quyền riêng tư hoạt động (Activity Privacy)** → bật **Chia sẻ hoạt động được phát hiện của bạn (Share your detected activities with others)**.
  - Đảm bảo trạng thái tài khoản Discord của bạn không để ở chế độ *Ẩn danh (Invisible)*.
- **PUBG Mobile chỉ hiện "Đang chơi" mà chưa hiện Bản đồ / Chế độ:**
  - Kiểm tra đã bật tích **PUBG Vision OCR** ở tab *Tổng quan* chưa.
  - Nếu màn hình điện thoại đang khóa hoặc tối đen, hãy mở sáng màn hình trong game.

---

## 🛠️ Tham khảo dành cho nâng cao & lập trình viên

### Tham số dòng lệnh (`Discord-RPC-Android.exe`)
```powershell
Discord-RPC-Android.exe --minimized     # Mở ứng dụng ẩn ngay dưới khay hệ thống
Discord-RPC-Android.exe --cli           # Chạy chế độ dòng lệnh trong Terminal
Discord-RPC-Android.exe --list-games    # Liệt kê danh sách game phát hiện trên điện thoại
Discord-RPC-Android.exe --once          # Kiểm tra và cập nhật trạng thái đúng 1 lần rồi thoát
Discord-RPC-Android.exe --check-update  # Kiểm tra bản cập nhật mới từ GitHub
Discord-RPC-Android.exe --install       # Cài đặt ứng dụng vào Windows & tạo shortcut
Discord-RPC-Android.exe --uninstall     # Gỡ cài đặt khỏi Windows
Discord-RPC-Android.exe --version       # Hiển thị phiên bản
```

### Tự biên dịch từ mã nguồn
- **Bản PC Windows (Rust — `rust_app/`):**
  ```powershell
  cd rust_app
  cargo test
  cd ..
  .\.venv\Scripts\python.exe build_exe.py
  ```
- **Bản Android độc lập (Kotlin — `android_app/`):**
  ```powershell
  cd android_app
  gradle assembleRelease
  ```
