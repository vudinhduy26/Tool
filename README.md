# HƯỚNG DẪN SỬ DỤNG TOOL AUTO TIẾU NGẠO GIANG HỒ (TNGH)

Tool hỗ trợ tự động hoàn toàn bằng nhận diện hình ảnh & chữ tiếng Việt offline (**RapidOCR**), **không can thiệp bộ nhớ game**, gồm 3 tính năng chính:
1. **Mua Thương Thành (`J`) & Lọc Túi `B`** (mua đồ theo hàng đợi, lọc OPT xanh + kỹ năng 12 môn phái, cất đồ ngon vào Túi Đế Vương, tự hủy đồ rác & sắp xếp).
2. **Tẩy Luyện Tứ Linh (`Đúc lại Truyền Kỳ`)**: tự mở bảng Đúc lại, tẩy lần lượt cả **4 món Tứ Linh** với 4 bộ OPT riêng biệt, xong món này tự click phải đổi sang món tiếp theo.
3. **Tẩy Luyện Vũ Khí**: tự bấm tẩy và dừng khi ra đủ dòng thuộc tính mong muốn.

> **Hỗ trợ mọi màn hình & độ phân giải:** Tool tự động căn cửa sổ game (`xajh.exe`) vào chính giữa màn hình hiện tại và tự quy đổi toàn bộ tọa độ theo khung hiển thị bên trong game — có thể mang sang máy khác hoặc kéo sang màn hình phụ mà không bị lệch tọa độ.

---

## 1. Cài đặt lần đầu (cho máy mới)

1. Cài **Python 3.10 – 3.12** (tải từ Microsoft Store hoặc [python.org](https://www.python.org/downloads/), nhớ tick **Add Python to PATH**).
2. Mở **PowerShell** hoặc **CMD**, dán lệnh sau rồi nhấn **Enter** để cài thư viện cần thiết:
   ```bash
   pip install rapidocr onnxruntime mss pynput opencv-python pywin32 pillow numpy
   ```
3. Mở game **Tiếu Ngạo Giang Hồ** (`xajh.exe`) ở **chế độ cửa sổ** (khuyên dùng `1440×900` hoặc tỷ lệ `16:10`).
4. Vào thư mục `auto_tay_luyen` → **nháy đúp vào `run_tool_admin.bat`** để chạy với quyền **Administrator** *(bắt buộc chạy quyền Admin thì game mới nhận click và phím tắt)*.
   - Lần đầu mở, tool sẽ mất khoảng 5–10 giây để tải bộ nhận diện chữ tiếng Việt (offline). Khi góc phải báo **`Đang chạy quyền Admin`** và trạng thái **`Sẵn sàng`** là dùng được ngay.

---

## 2. Bảng phím tắt toàn cục

| Chế độ | Phím Bắt đầu | Phím Dừng khẩn cấp |
| :--- | :---: | :---: |
| **Tab 1 — Mua Thương Thành & Lọc Túi B** | `F7` | `F8` hoặc `ESC` |
| **Tab 2 — Tẩy Luyện Tứ Linh (4 món)** | `F5` | `F6` hoặc `ESC` |
| **Tab 3 — Tẩy Luyện Vũ Khí** | `F9` | `F10` hoặc `ESC` |

> **Thanh công cụ trên cùng:**
> - **`🧲 Căn giữa game`**: Đưa cửa sổ game `xajh.exe` về chính giữa màn hình hiện tại.
> - **`📌 Lưu vị trí game`**: Lưu lại kích thước/vị trí cửa sổ game hiện tại nếu muốn.

---

## 3. Hướng dẫn Tab 1: Mua Thương Thành & Lọc Túi B (`F7` / `F8`)

### Bước 1: Kiểm tra căn chỉnh Túi B & Shop J
- Tick bật **`Tự bấm B/J & kéo Túi + Shop về đúng vị trí chuẩn khi bắt đầu`**.
- Bấm **`Test căn B & J`** để tool tự căn giữa game, tự bấm `B` mở Túi và bấm `J` mở Thương Thành, kéo cả 2 về đúng vị trí chuẩn và bấm sẵn tab `SET PHƯỢC HỒN`.
- *(Nếu trên máy mới tỷ lệ game khác làm nhận diện chưa khớp, hãy xếp sẵn Túi B & Shop J gọn gàng rồi bấm **`Lưu tiêu đề Túi B`** và **`Lưu tiêu đề Shop J`** 1 lần duy nhất.)*

### Bước 2: Thiết lập điều kiện lọc đồ ngon
- **Bộ OPT thuộc tính (Mục 5)**:
  - Chỉnh **`Số dòng tối thiểu cần đạt`** (VD: `3` hoặc `4`).
  - Thêm/bật các dòng cần lấy (VD: `Lực Đạo`, `Ngoại Công`, `Thể Phách`, `Sinh Lực`, `Giảm Kháng Thổ`...).
  - Hỗ trợ dấu **`|`** để lọc **HOẶC** trong 1 dòng (VD: `Sát Thương Thổ|Giảm Kháng Thổ`).
  - Có thể đặt **`Giá trị >=`** (để trống nếu lấy bất kỳ) và tick **`Bắt buộc`** cho dòng không thể thiếu.
- **Lọc theo 12 Môn Phái & Kỹ năng dame chính (Mục 4)**:
  - Tick **`Bật lọc theo Môn Phái đã tích`** và chỉnh **`Kỹ năng >= +3`**.
  - Tick các môn phái muốn lấy và nhập tên kỹ năng dame chính bên cạnh (VD: `Hoa Sơn` → `Hữu Phong`, `Thiếu Lâm` → `Cuồng Phong`, `Hành Sơn` → `Bát Phương`). Để trống ô tên kỹ năng nếu muốn lấy mọi kỹ năng của phái đó.

### Bước 3: Thiết lập Hàng đợi Thương Thành & Túi Đế Vương
- **Mục 2 (Túi Đế Vương)**:
  - Chọn chế độ **`Kéo thả sang Túi Đế Vương`** để tool tự cất đồ ngon sang Túi Đế Vương (tự nhận diện ô trống và **tự lăn chuột xuống 100/100 ô** khi đầy 20 ô đầu).
  - Tool có **khóa an toàn 2 lớp**: sau khi kéo đồ ngon sẽ tự kiểm tra xem ô cũ đã trống chưa, nếu chưa sẽ thử lại hoặc **dừng khẩn cấp** để tuyệt đối không bao giờ hủy nhầm đồ ngon.
- **Mục 3 (Hàng đợi Thương Thành)**:
  - Bấm **`+ Thêm món (túi xanh)`** để thêm nhiều món muốn treo săn liên tiếp.
  - **`SL`**: số lượng mua mỗi đợt (VD: `100`).
  - **`Lấy(0=∞)`**: đặt `0` nếu muốn lấy hết tất cả đồ ngon tìm thấy mà không dừng/không chuyển món; đặt `1`, `2`... nếu muốn đủ số món ngon đó thì tự chuyển sang món tiếp theo trong hàng đợi.
  - **`Đợt(0=∞)`**: đặt `0` để treo liên tục qua đêm.

### Bước 4: Chạy & Tính năng Tự nhường chuột
- Bấm **`Test ô #1`** để kiểm tra xem tool có đọc đúng các dòng OPT xanh ở ô đầu tiên không.
- Bấm **`BẮT ĐẦU LỌC TÚI (F7)`** để chạy.
- Khi bật **`Tự nhường chuột, chạy lại sau(s)`**: bất cứ lúc nào bạn nhích chuột làm việc khác, tool sẽ **tạm dừng ngay lập tức** để nhường chuột; khi bạn thả chuột rảnh đủ số giây đã cài (VD: `3.0s` hoặc `5.0s`), tool tự bật lại cửa sổ game và lọc tiếp!

---

## 4. Hướng dẫn Tab 2: Tẩy Luyện Tứ Linh (`F5` / `F6`)

Tool tự động chạy trọn quy trình: **Kiểm tra Túi `B` → bấm `Cấp T.Bị` → `Truyền Kỳ` → `Đúc lại Truyền Kỳ` → tẩy lần lượt từng món Tứ Linh → xong món này tự click phải đổi sang món tiếp theo**.

### Bước 1: Thiết lập bộ OPT riêng cho từng món (Mục 1 & Mục 3)
- Tick chọn những món muốn tẩy trong 4 món:
  1. **Thanh Long Giới Chỉ**
  2. **Bạch Hổ Giới Chỉ**
  3. **Huyền Vũ Hộ Phù** *(mặc định: Sinh Lực, Thể Phách, Kháng Hỏa, Kháng Độc, Kháng Thổ)*
  4. **Chu Tước Hộ Phù** *(mặc định giống Huyền Vũ, có nút **`Chép Huyền Vũ → Chu Tước`** để đồng bộ nhanh)*
- Click vào tên từng món để chỉnh bộ OPT riêng, **`Số dòng tối thiểu cần đạt`**, **`Giá trị >=`** và **`Bắt buộc`** cho món đó.
- Tick **`Xong món này tự chuyển món tiếp theo`** để tool tự roll hết tất cả các món đã tick.

### Bước 2: Kiểm tra thao tác mở & đọc OPT xanh (Mục 2)
- Các tọa độ chuẩn (`Cấp T.Bị`, `Truyền Kỳ`, `Đúc lại TK`, `Rèn lại`, 4 ô món Tứ Linh) đã được lưu sẵn theo hệ tọa độ tương đối.
- Bấm **`Test mở Đúc lại`** để kiểm tra tool tự mở bảng `Đúc lại Truyền Kỳ`.
- Bấm **`Test OCR`** để kiểm tra tool tự trỏ chuột vào ô Tứ Linh, đợi tooltip hiện và cắt riêng **5 dòng OPT xanh lá** (tự bỏ dòng xanh dương cố định `Thể Phách + 142 / Căn Cốt + 142`, bỏ ngọc khảm và bỏ bảng `Thuộc tính bộ` bên phải).
- Bấm **`BẮT ĐẦU TỨ LINH (F5)`** để chạy tự động cả 4 linh! Khi trúng món nào, tool sẽ kêu bíp, tự lưu ảnh vào thư mục `matches/` rồi tự click phải sang món kế tiếp.

---

## 5. Hướng dẫn Tab 3: Tẩy Luyện Vũ Khí (`F9` / `F10`)

1. Bấm **`Làm mới`** ở ô **`Cửa sổ game:`** và chọn đúng cửa sổ `LouLx Game - VN - ...`.
2. Bấm **`Chọn điểm`** cho **`Nút Tẩy Luyện`** và **`Chọn vùng`** kéo bọc vùng hiển thị dòng thuộc tính vũ khí.
3. Bấm **`Test OCR`** để kiểm tra độ chính xác.
4. Cài điều kiện dòng mong muốn ở Mục 2 → bấm **`BẮT ĐẦU (F9)`** (`F10` hoặc `ESC` để dừng).

### Chụp OCR khi game bị che

- WGC cần Python 3.11 trở lên, Windows 10 phiên bản 2004 trở lên hoặc Windows 11, và GPU hỗ trợ WGC. Cài thêm `python -m pip install -r requirements-wgc.txt` bằng Python dùng để chạy tool.
- Trong tab **Vũ Khí**, bấm **Làm mới**, chọn đúng cửa sổ game có `[ID:…]`, rồi chọn **Windows Graphics Capture (HWND)** ở **Kiểu chụp OCR**. Tuỳ chọn này được lưu cho **Test OCR** và **F9**. Chọn **Màn hình (tiền cảnh)** để về cách chụp mặc định.
- Để thử khi game bị che, giữ game ở chế độ cửa sổ, chọn **Rê ngầm**, che vùng OCR bằng cửa sổ khác rồi bấm **Test OCR**. Mở **Xem ảnh gốc và khung quét** và kiểm tra ảnh thuộc đúng cửa sổ, đủ 5 OPT và dòng kỹ năng. Game cần tiếp tục dựng ảnh và nhận rê ngầm để hiện tooltip. Test OCR chỉ thử rê và đọc ảnh.
- Trước khi thử, mở đúng mục **Tẩy Luyện**, chọn điểm rê ở tâm biểu tượng vũ khí, chọn vùng chứa đủ 5 OPT và dòng kỹ năng, rồi để tooltip đóng. Với **WGC + Rê ngầm**, tool chụp trước khi gửi và kiểm tra tooltip ở hai frame mới sau khi gửi. Nhật ký báo riêng việc gửi thông điệp và việc xác nhận tooltip. Nếu báo **Win32 5 (Access denied)**, kiểm tra tool và game đang chạy ở mức quyền nào. Tool dừng ở lỗi gửi và giữ nguyên quyền đang chạy.
- Để đối chiếu khi game ở tiền cảnh, mở lại tool bằng `run_tool_admin.bat` nếu cần, chọn đúng cửa sổ game, rồi bấm **Test OCR rê ngầm (tiền cảnh)** một lần. Tool yêu cầu Windows đưa game lên trước, dùng WGC và chạy cùng đường rê sáu bước bằng thông điệp cửa sổ. Để con trỏ thật cách xa biểu tượng và giữ game ở tiền cảnh trong lúc thử. Xem các dòng `[Test OCR tiền cảnh]` trong nhật ký để biết số bước gửi và kết quả tooltip.
- Với WGC, rê hoặc click bằng chuột thật vẫn cần game ở tiền cảnh và điểm thao tác phải nhìn thấy. Khi dùng F9, tool kiểm tra lại tooltip từ frame mới trước mỗi lần bấm. Nếu ảnh đen, frame không cập nhật, cửa sổ bị thu nhỏ, mất hoặc đổi khung, hay tooltip thiếu hoặc đổi, hãy xem thông báo dừng và chạy lại Test OCR.

---

## 6. Lưu ý & Xử lý lỗi thường gặp

- **Mở `run_tool_admin.bat` nhưng game không nhận click:**
  - Chắc chắn bạn đã bấm **Yes** ở hộp thoại UAC (góc trên bên phải tool phải hiện xanh **`✔ Đang chạy quyền Admin`**).
- **Tooltip hiện chậm khiến OCR đọc thiếu dòng hoặc đọc nhầm nền:**
  - Tăng **`Đợi tooltip(s)`** lên khoảng `0.6s – 1.1s` (tùy độ mượt máy/mạng).
- **Hủy đồ rác bằng `Nhấn Enter` không ăn ở một số bản game:**
  - Bấm **`Chọn điểm`** ở dòng **`Nút Xác nhận hủy:`** (Tab 1, Mục 2) rồi chấm thẳng vào nút **`✔ Xác nhận`** trên hộp thoại hỏi hủy — tool sẽ click trực tiếp vào nút đó.
- **Đang chạy mà không dừng được:**
  - Nhấn phím **`ESC`** trên bàn phím để dừng khẩn cấp mọi tab ngay lập tức.
- **Ảnh chụp các món đồ ngon / Tứ Linh đã trúng:**
  - Được tự động lưu trong thư mục `auto_tay_luyen/matches/` để bạn xem lại bất cứ lúc nào.
