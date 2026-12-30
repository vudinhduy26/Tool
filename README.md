# HƯỚNG DẪN SỬ DỤNG TOOL AUTO TIẾU NGẠO GIANG HỒ (TNGH)

Tool hỗ trợ tự động bằng nhận diện hình ảnh và đọc chữ tooltip qua hook **Frida chỉ đọc** (Túi B, Tứ Linh, Vũ Khí; RapidOCR chỉ còn dùng ở Túi B cho dòng 'Dùng', và ô số lượng khi mua nếu đã tắt Frida), **không sửa bộ nhớ game**, gồm 3 tính năng chính:
1. **Mua Thương Thành (`J`) & Lọc Túi `B`** (mua đồ theo hàng đợi, lọc OPT xanh + kỹ năng 12 môn phái, cất đồ ngon vào Túi Đế Vương, tự hủy đồ rác & sắp xếp).
2. **Tẩy Luyện Tứ Linh (`Đúc lại Truyền Kỳ`)**: tự mở bảng Đúc lại, tẩy lần lượt cả **4 món Tứ Linh** với 4 bộ OPT riêng biệt, xong món này tự click phải đổi sang món tiếp theo.
3. **Tẩy Luyện Vũ Khí**: tự bấm tẩy và dừng khi ra đủ dòng thuộc tính mong muốn.

> Tab Túi B lưu vùng và nút tương đối theo phần hiển thị bên trong cửa sổ game (`xajh.exe`). Khi giao diện game đổi bố cục, hãy chọn lại các vùng và nút đã đổi.

---

## Bố cục và thao tác an toàn

- Chọn PID trên thanh đầu. Nút chạy, dừng và trạng thái luôn hiện khi cuộn. Bấm **Xem chi tiết** để đọc hết thông báo dài.
- Khi cửa sổ hẹp, dùng **Thiết lập**, **Hiệu chỉnh & thử** hoặc **OCR & nhật ký** để cuộn nhanh đến từng nhóm. Dấu **+** mở các mục tọa độ, thử thao tác và nâng cao.
- Trong **Mua & lọc Túi B**, chọn **Tọa độ mua và thử nhập số lượng**. **Thử nhập SL • Không mua** chỉ thử nhập và đọc lại số lượng. **Mua thật…** hỏi xác nhận trước khi thực hiện giao dịch với món có dấu ▶.
- **F7 chạy thật**, có thể hủy đồ và tự mua khi bật **Tự mua thật**. Hộp xác nhận ở nút mua thủ công không áp dụng cho F7. Kiểm tra PID, số lượng, điều kiện giữ đồ và tọa độ trước khi chạy. Dừng bằng F8 hoặc Esc.

## Nhiều màn hình, mỗi màn một mức Scale

- Game không hỗ trợ DPI cao nên Windows phóng to cả cửa sổ game theo mức **Scale** (Display settings) của màn hình đang chứa game. Ví dụ màn chính 150%, màn phụ 100%: cùng một game nhưng trên màn phụ chữ tooltip nhỏ hơn 1,5 lần.
- Tool đưa ảnh tooltip của cả 3 tab về đúng cỡ như khi game nằm trên **màn chính** trước khi tách dòng và OCR (hệ số = DPI màn chính / DPI màn chứa game). Tab Túi B đổi luôn **Rộng/Cao tooltip** và các lề cố định theo hệ số đó. Trên màn chính hệ số luôn là ×1.00, không đổi gì.
- Nhật ký có dòng `[DPI] màn chứa game=… DPI=… | màn chính DPI=… | game không hỗ trợ DPI, DPI cửa sổ=96 | client=… | hệ số chuẩn hóa tooltip=×…` và `ảnh tooltip W×H px → chuẩn hóa … px`. Nếu vẫn đọc sai, gửi lại các dòng này cùng mức Scale và độ phân giải của từng màn hình.
- Tab Vũ Khí (F9): kéo game sang màn khác khi đang chạy thì tool không bấm theo tọa độ cũ, chờ game đứng yên 0,6 giây rồi đo lại và đọc lại từ đầu. Nếu khung game đổi kích thước (kể cả do màn kia khác DPI) thì tool dừng và báo chọn lại. Tab Túi B và Tứ Linh: khi chạy với chế độ Không chiếm chuột (WGC) hoặc khi Túi B đã khóa vị trí game, tool dừng và báo đổi vị trí; bấm chạy lại sau khi kéo xong.
- Nên chọn vùng và điểm (Test đọc, lưới Túi B…) khi game đang ở **màn chính**.

## 1. Cài đặt lần đầu (cho máy mới)

1. Dùng Windows 10 x64 từ build 19041 hoặc Windows 11 x64 có Internet. Giải nén đầy đủ vào thư mục có quyền ghi. Nếu dùng bản main cũ tại bac1c4e, chỉ cần thêm hai file mới `CaiDat.bat` và `ChayTool.bat` bên cạnh `app.py`.
2. Nháy đúp **CaiDat.bat** bằng tài khoản thường. Tool ưu tiên Python 3.12 rồi 3.11 x64 có Tk và pip. Khi thiếu, tool tải Python 3.12.10 từ python.org, đối chiếu SHA-256 rồi cài cho tài khoản hiện tại, giữ nguyên PATH. Nếu Python 3.12 đã đăng ký nhưng hỏng, hãy dùng Modify/Repair trước.
3. Chờ báo thành công sau khi cài ba nhóm thư viện trong `.venv-tngh`, kiểm tra pip, Frida, WGC và chạy thử OCR. Cho phép tải từ PyPI và ModelScope. Nếu lỗi DLL, kiểm tra Microsoft Visual C++ Redistributable x64. Có thể chạy lại bộ cài. Khi chuyển máy, bỏ qua thư mục `.venv-tngh` và cài lại.
4. Nháy đúp **ChayTool.bat** và đồng ý yêu cầu quyền quản trị khi muốn dùng tool. Với bản main cũ, các shortcut cũ vẫn gọi Python hệ thống. Mở game ở chế độ cửa sổ (khuyên dùng 1440×900 hoặc tỷ lệ 16:10).

### Cấu hình trên máy mới

Sao lưu các tệp `config.json`, `bag_config.json` và `window_layout.json` hiện có nếu muốn giữ thiết lập. Khi các tệp này vắng mặt, tool dùng mặc định và tạo lại từng tệp khi bạn lưu thiết lập tương ứng. Bạn cũng có thể sao chép các tệp `*.example.json` bên dưới và bỏ chữ `.example` trong tên.

- [config.example.json](config.example.json) dùng mặc định cho tab Vũ Khí. Chọn lại cửa sổ, nút và vùng OCR trên máy mới.
- [bag_config.example.json](bag_config.example.json) dùng mặc định cho tab Túi B. Chọn lưới Túi B, các nút và vùng khác theo chế độ lọc bạn dùng.
- [window_layout.example.json](window_layout.example.json) khởi tạo vị trí cửa sổ trống. Bấm **Lưu vị trí game** nếu cần lưu vị trí trên máy hiện tại.

### Bản EXE (không cần cài Python)

1. Giải nén `TNGH-Tool-<sha>.zip` vào thư mục có quyền ghi rồi mở `TNGH-Tool\TNGH-Tool.exe`. Tool tự xin quyền quản trị như **ChayTool.bat** để Frida gắn được game. Bản EXE giữ nguyên Frida, rê ảo, click ngầm và WGC.
2. `config.json`, `bag_config.json`, `tu_linh_config.json`, `game_target.json`, `window_layout.json`, `logs\`, `matches\`, `templates\` và `crash.log` nằm cạnh `TNGH-Tool.exe`. Gói ZIP không chứa các tệp này nên giải nén bản mới đè lên thư mục cũ vẫn giữ cấu hình. Mẫu trống nằm trong `cau_hinh_mac_dinh\`. Muốn dùng cấu hình của bản Python, chép các tệp `*.json` và thư mục `templates` sang cạnh exe.
3. `TNGH-Tool.exe --self-test` mở ba tab, nạp Frida, gắn thử vào `ping.exe` 32-bit, kiểm tra WGC và OCR ảnh tạo tại chỗ rồi ghi `self_test.txt`. Dòng cuối phải là `PASS`. Lệnh này không gắn vào game.

Dựng lại trên máy có Python 3.12 x64 (`py -3.12-64`), Internet và Visual Studio 2022 Build Tools (thư mục `Microsoft.VC143.CRT` x64): chạy `.\build_exe.ps1` ở gốc repo. Script tạo `.venv-exe` theo `exe\requirements.lock`, tải hai mô hình RapidOCR có kiểm SHA-256 và dựng PyInstaller onedir tại `.build-exe\dist\TNGH-Tool` cùng `.build-exe\TNGH-Tool-<sha>.zip`. Thêm `-Setup -Compiler '<đường dẫn ISCC.exe>'` để tạo `TNGH-Tool-Setup-<sha>.exe` cài cho tài khoản hiện tại, không cần quyền quản trị.

---

## 2. Bảng phím tắt toàn cục

| Chế độ | Phím Bắt đầu | Phím Dừng khẩn cấp |
| :--- | :---: | :---: |
| **Tab 1 — Mua Thương Thành & Lọc Túi B** | `F7` | `F8` hoặc `ESC` |
| **Tab 2 — Tẩy Luyện Tứ Linh (4 món)** | `F5` | `F6` hoặc `ESC` |
| **Tab 3 — Tẩy Luyện Vũ Khí** | `F9` | `F10` hoặc `ESC` |

> **Thanh công cụ trên cùng:**
> - **`🎮 Game`**: chọn đúng game khi mở nhiều cửa sổ `xajh.exe`. Hộp chọn liệt kê PID, tiêu đề cửa sổ, khung và đường dẫn exe; có thể chọn dòng, gõ PID, hoặc bấm **Lấy game dưới chuột (3 giây)** rồi đưa chuột lên cửa sổ game. Cả 3 tab (hook rê ảo, cửa sổ, chụp WGC, click ngầm, căn cửa sổ) dùng đúng game đã chọn. Lựa chọn lưu ở `game_target.json`; khi game mở lại với PID mới, tool nhận lại game có cùng đường dẫn exe nếu chỉ có một game như vậy. Đã chọn mà không thấy game thì tool báo lỗi, không bao giờ chuyển sang game khác. **Tự dò (bỏ chọn)** quay về cách cũ (lấy `xajh.exe` đầu tiên).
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
- Nhãn vùng và nút hiển thị theo pixel màn hình khi game đang mở. Nếu vùng/nút ra ngoài client hoặc màn hình, tool sẽ yêu cầu chọn lại trước khi quét. Nhật ký **`[Tọa độ px]`** ghi độ phân giải, DPI, khung game và lưới đã quy đổi lúc bắt đầu.
- Khi kiểm tra qua điều khiển từ xa, giữ yên chuột sau khi bấm **`Test ô #1`**. Dòng **`[Test ô #1]`** ghi điểm đích, kết quả gọi Win32 và vị trí con trỏ đo được. Với chế độ chạy ngầm, test gửi thông điệp rê vào cửa sổ game nên con trỏ thật đứng yên.
- Với máy dùng cấu hình cũ, các tọa độ được quy đổi từ khung tham chiếu trong `window_layout.json` khi mở tab Túi B, rồi lưu theo định dạng mới khi lưu thiết lập. Nếu game đổi bố cục giữa chế độ cửa sổ và toàn màn hình, hãy kiểm tra lại vị trí các bảng và chọn lại vùng/nút nếu cần.
- Bấm **`BẮT ĐẦU LỌC TÚI (F7)`** để chạy.
- **`Hủy nhanh theo tín hiệu game`** (khung **Tốc độ & Tự nhường chuột**, mặc định bật): mỗi thao tác hủy chờ đúng tín hiệu của game thay vì nghỉ cố định; bỏ tick là về tốc độ cũ. Chi tiết trong [HUONG_DAN_SU_DUNG.md](HUONG_DAN_SU_DUNG.md).
- **`Lọc loạt`** (cùng khung, đang thử, mặc định tắt): đọc OPT cả lưới từ bộ nhớ game, so mẫu với bảng thật, cất món đạt trước rồi hủy loạt món không đạt.
- Khi bật **`Tự nhường chuột, chạy lại sau(s)`**: bất cứ lúc nào bạn nhích chuột làm việc khác, tool sẽ **tạm dừng ngay lập tức** để nhường chuột; khi bạn thả chuột rảnh đủ số giây đã cài (VD: `3.0s` hoặc `5.0s`), tool tự bật lại cửa sổ game và lọc tiếp!

### Bước 5 (thử nghiệm): Không chiếm chuột (rê ảo + click ngầm + WGC)
> **Rủi ro tài khoản:** giống **Rê ảo** ở tab Vũ Khí, chế độ này gắn Frida vào `xajh.exe` (có Perfect Protector). Chỉ dùng trên game/server bạn tự quản lý. Cần cài `requirements-hook.txt` và `requirements-wgc.txt`, chạy tool cùng mức quyền Admin với game.

- Tích **`Không chiếm chuột (rê ảo + click ngầm + WGC)`** (mặc định tắt). Khi bật: rê ô bằng vị trí giả của hook + `WM_MOUSEMOVE`; click, chuột phải, kéo, lăn bằng `PostMessage` với vị trí giả trùng điểm thao tác; phím Enter/B/J và số lượng bằng `WM_KEYDOWN/WM_CHAR/WM_KEYUP`; mọi ảnh chụp bằng WGC theo HWND game. Tool không ẩn mình, không đưa game lên trước, bỏ **Tự nhường chuột**. Game bị thu nhỏ hoặc đóng thì tool dừng và báo rõ.
- Thử từng bước trước khi chạy F7, mỗi nút chỉ làm đúng một việc rồi gỡ hook:
  1. **`Rê ảo ô #1`**: rê ô #1, chụp, OCR. Xem dòng `chênh lệch=…, chữ xanh=… → tooltip ĐÃ hiện/đổi` và ảnh xem trước.
  2. **`Thử sắp xếp ngầm`**: chỉ bấm nút Sắp xếp. Để trống xen vài ô đầu trước khi bấm để thấy `lưới Túi B ĐÃ đổi`.
  3. **`Thử chuyển ô`**: chuột phải ở dòng `Dùng` rồi chuyển món ở ô #1 sang ô trống đầu tiên của Túi Đế Vương. Xem `THÀNH CÔNG` hoặc cảnh báo.
  - `Test ô #1`, `Test lăn`, `Test căn B & J`, `Mua thật…` cũng chạy ngầm khi chế độ đang bật.
- Mỗi bước thử ghi `[Không chiếm chuột] … tool=(x, y) client=(x, y) GetCursorPos giả=(x, y) lParam=0x…`. Khi chạy F7, tool chỉ ghi lần đầu của mỗi loại thao tác. Dòng `Rê ảo: đã gỡ hook … GetCursorPos giả N lần` cho biết game có hỏi vị trí giả.
- Khi game không nhận một bước ngầm, tool không đoán:
  - Rê ảo mà tooltip không đổi thì tool **không đọc, không hủy** ô đó. Sau 3 ô liên tiếp như vậy, tool dừng.
  - Chuột thật nằm trên cửa sổ game thì tool tạm không rê/đọc/hủy cho tới khi chuột rời đi, vì game nhận cả chuột thật.
  - Chuyển đồ ngon lỗi thì tool dừng khẩn cấp ngay, không bấm thử lại. Nếu game hiện hộp xác nhận Hủy, bấm **Hủy/Không**.
  - Bấm phím B/J hay kéo bảng không ăn thì tool dừng trước khi bấm vào lưới.
- **Đọc ô SL bằng Frida (mặc định, khi bật `Đọc tooltip bằng Frida`)**: tool đọc thẳng chữ trong ô `Edt_InputNum` của hộp Mua thương thành, không OCR. Ô phải trống sau khi xóa, đúng SL sau khi gõ, và đúng lần nữa ngay trước khi bấm Mua. Đọc ra số khác, ô trống, mẫu cũ, hộp đóng/đổi hoặc mất Frida thì dừng, **không bấm Mua** và không chuyển sang OCR. Hiện chỉ hỗ trợ bản game TNGH_FREE đã đối chiếu; bản khác dừng trước khi click, muốn dùng OCR thì bỏ tick Frida. Log ghi `[SL Frida PID=…]` kèm các giá trị đọc được. Dòng `Nguyên Bảo` trong hộp Mua là tổng tiền của lần mua, không phải số dư.
- **Mua khi đã tắt Frida, đọc SL bằng OCR (F7, `Mua thật…`, `Thử nhập SL • Không mua`)**: tool click món, click Ô Số lượng, **xóa sạch** giá trị cũ (kể cả số 1 game điền sẵn), đọc lại ô phải **trống**, rồi mới gõ SL, sau đó đọc lại **hai lần** và chỉ bấm Mua khi cả hai lần ô chỉ có đúng một số bằng SL. Xóa không được (game tự điền lại), đọc ra số khác (ví dụ `1100` khi SL 100), hai số, hoặc không đọc được số thì tool dừng, **không bấm Mua**. Chưa chọn Ô Số lượng thì tool không mua. Gõ phím số xong mà ô vẫn trống (game nhận phím nhưng không ra chữ số, thường do bộ gõ/ngôn ngữ bàn phím của game) thì tool chờ thêm, đọc lại, rồi chọn lại ô, xóa, xác nhận trống và gõ lại bằng ký tự; vẫn phải đọc đúng hai lần mới bấm Mua. Phím ngầm chỉ gửi `WM_KEYDOWN`/`WM_KEYUP` như bàn phím thật; game tự sinh ký tự (trước đây gửi thêm `WM_CHAR` nên mỗi số vào hai lần: `100` thành `1100`). F7 bấm Mua một lần mỗi đợt; nếu 15 giây chưa thấy đồ về thì dừng và báo, **không tự mua lại**. `Thử nhập SL • Không mua` làm đủ các bước trên trừ bấm Mua, để thử an toàn không tiêu tiền; xong hãy tự đóng hộp mua trong game.
  - Sắp xếp không ăn thì tool dừng như khi Túi B bị kẹt.
  - Game khựng/lag không vẽ frame mới thì tool chờ thêm tới khoảng 4 giây rồi chụp lại, quá lâu mới dừng. Game bị che kín hoặc thu nhỏ có thể ngừng vẽ: để game hiện ít nhất một phần trên màn hình.
  - Hook mất kết nối với game giữa chừng thì tool tự gắn lại (tối đa 2 lần mỗi lượt) rồi làm lại đúng thao tác đó; gắn lại không được thì dừng, không thao tác tiếp.
  - Khi chế độ đang bật, tool không bao giờ dùng chuột/phím thật, kể cả ở bước mua Thương Thành.
- **`Ghi chuột thật (5s)`**: gắn hook chỉ để ghi (không giả gì) trong 5 giây, chủ bấm nút Sắp xếp bằng chuột thật một lần. Tool ghi lại theo mốc ms: game gọi `GetAsyncKeyState`/`GetKeyState` nút chuột trả gì, `GetCursorPos`, `ScreenToClient`, `GetCapture`/`SetCapture`, `GetActiveWindow`/`GetFocus`, và các thông điệp chuột game lấy ra (`lParam`, `MSG.pt`). Mỗi cách thử của `Thử sắp xếp ngầm` cũng được ghi như vậy, nên so hai bản là thấy click ngầm còn khác chuột thật ở đâu. Tóm tắt nằm trong nhật ký; bản đầy đủ ở `logs/trace_chuot_that_*.json` và `logs/trace_click_ngam_*.json`.
- Thông điệp chuột gửi bằng `PostMessage` mang `MSG.pt` là vị trí chuột THẬT lúc gửi; hook sửa `MSG.pt` thành vị trí chuột giả khi game lấy thông điệp ra (log: `sửa MSG.pt N lần`).
- **Tọa độ click ngầm:** game không hỗ trợ DPI cao nên Windows tự chia `lParam` thông điệp chuột theo tỷ lệ DPI. Tool gửi tọa độ client **vật lý** (pixel thật) để game nhận đúng như khi bấm tay. Ghi vết ngày 21/12: bấm tay vào Sắp xếp game nhận `lParam=(1024, 527)`; bản cũ gửi tọa độ đã chia sẵn `(1026, 522)` nên game nhận `(684, 348)` và bấm trượt.
- **`Thử sắp xếp ngầm`** gửi đúng **một** cú click ngầm theo cách đang cấu hình, rồi chỉ đọc lại lưới (tối đa khoảng 2 giây, so từng ô). Lưới đổi thì báo `lưới ĐÃ đổi (N ô đổi)`; chưa đổi thì báo `CHƯA xác nhận` và **không bấm lại**. Cách mặc định là **PostMessage thường**, cách đã sắp xếp được trong game ngày 21/12; cấu hình cũ có `no_mouse_click_style: "activate"` (do bản trước tự lưu, chưa từng xác nhận) được tự chuyển về cách này. Hai cách giả kích hoạt game vẫn còn trong code nhưng nút Test không tự thử lần lượt nữa.
- Khi click/kéo/gõ, hook báo cho game nút hoặc phím đang nhấn giả (`GetAsyncKeyState`, `GetKeyState`, `GetCapture`) từ lúc nhấn tới ngay trước lượt nhả, mỗi lần nhấn giữ khoảng 0,1 giây. Giá trị giả giống Windows thật: `GetAsyncKeyState` trả `0x8001` ở lần hỏi đầu sau khi nhấn, sau đó `0x8000`; nhấn và nhả xong giữa hai lần hỏi thì trả `0x0001`; `GetKeyState` trả `0xFF80`. Dòng `Rê ảo: đã gỡ hook …` ghi số lần phím/nút giả, số lần game hỏi nút chuột (tách riêng GetAsyncKeyState và GetKeyState), GetCapture giả, và các thông điệp game đã nhận.

---

## 4. Hướng dẫn Tab 2: Tẩy Luyện Tứ Linh (`F5` / `F6`)

> **Đọc bằng Frida (PR #18):** tab Tứ Linh và Vũ Khí đọc OPT và kỹ năng từ chuỗi chữ của game qua hook Frida chỉ đọc, không dùng OCR. Cần mở tool bằng quyền Admin. Đọc thiếu, ra kết quả cũ sau khi bấm, mất hook hoặc sai PID thì tool dừng, không bấm tiếp. Ảnh chụp vùng quét chỉ dùng để xác nhận tooltip đang hiện.

Tool tự động chạy trọn quy trình: **kiểm tra bảng → mở phần còn thiếu (Túi `B` → `Cấp T.Bị` → `Truyền Kỳ` → `Đúc lại Truyền Kỳ`) → tẩy lần lượt từng món Tứ Linh → xong món này tự click phải đổi sang món tiếp theo**.

- **Vị trí lấy từ game:** Túi B, bảng Đúc lại Truyền Kỳ, nút **Rèn lại** và ô đặt món đều đọc từ bố cục của game, không cần ảnh mẫu và không cần chọn điểm. Bảng đang mở thì tool không bấm `B`, không kéo túi, không bấm `Cấp T.Bị` (nút này là nút bật/tắt, bấm lần nữa sẽ đóng bảng). Thiếu bảng nào thì mở đúng bước đó và xem lại rồi mới sang bước sau; không mở được thì dừng và ghi bảng cần mở.
- **Món tìm theo tên:** tool đọc tên món trong Túi B từ bộ nhớ game. Có hai món cùng tên thì cần chọn ô để chỉ món nào. Ô đã chọn chứa món khác tên thì tool tìm lại theo tên, không thấy thì dừng.
- **Trước mỗi lần Rèn lại:** đúng món phải đang nằm trong ô đúc, OPT chưa đổi kể từ lần đọc, và món chưa đạt bộ lọc. Món đã đạt thì không bao giờ bấm tiếp.
- **`Rèn lại dự phòng`** chỉ dùng khi giữa nút bị che, và điểm đã chọn phải nằm trong nút thật. Điểm nằm ngoài nút thì bị bỏ qua, có ghi log.

### Bước 1: Thiết lập bộ OPT riêng cho từng món (Mục 1 & Mục 3)
- Tick chọn những món muốn tẩy trong 4 món:
  1. **Thanh Long Giới Chỉ**
  2. **Bạch Hổ Giới Chỉ**
  3. **Huyền Vũ Hộ Phù** *(mặc định: Sinh Lực, Thể Phách, Kháng Hỏa, Kháng Độc, Kháng Thổ)*
  4. **Chu Tước Hộ Phù** *(mặc định giống Huyền Vũ, có nút **`Chép Huyền Vũ → Chu Tước`** để đồng bộ nhanh)*
- Click vào tên từng món để chỉnh bộ OPT riêng, **`Số dòng tối thiểu cần đạt`**, **`Giá trị >=`** và **`Bắt buộc`** cho món đó.
- Tick **`Xong món này tự chuyển món tiếp theo`** để tool tự roll hết tất cả các món đã tick.

### Bước 2: Kiểm tra trước khi chạy (Mục 2)
- Bấm **`Test mở Đúc lại`**: bảng đang mở thì tool chỉ báo đã mở, không bấm gì.
- Bấm **`Test đọc`**: tool tìm món theo tên, rê vào ô đó và ghi ra tên món cùng các dòng OPT. Nút này không bấm Rèn lại.
- Bấm **`Test Click`**: tool đọc món trước, món đã đạt bộ lọc thì không bấm; chưa đạt thì Rèn lại thật **một lần** (tốn nguyên liệu).
- Bấm **`BẮT ĐẦU TỨ LINH (F5)`** để chạy tự động cả 4 linh! Khi trúng món nào, tool sẽ kêu bíp, tự lưu ảnh vào thư mục `matches/` rồi tự click phải sang món kế tiếp.

### Bước 3 (thử nghiệm): Không chiếm chuột (rê ảo + click ngầm + WGC)
> **Rủi ro tài khoản:** giống Túi B và tab Vũ Khí, chế độ này gắn Frida vào `xajh.exe` (có Perfect Protector). Chỉ dùng trên game/server bạn tự quản lý. Cần cài `requirements-hook.txt` và `requirements-wgc.txt`, chạy tool cùng mức quyền Admin với game.

- Tích **`Không chiếm chuột (rê ảo + click ngầm + WGC)`** ở khung **Tốc độ & Tự nhường chuột** (mặc định tắt). Cơ chế dùng chung với Túi B: rê vào ô Tứ Linh bằng vị trí giả của hook; click **Rèn lại**, **Xác nhận**, chuột phải chọn món bằng `PostMessage`; phím `B` bằng `WM_KEYDOWN/WM_CHAR/WM_KEYUP`; ảnh chụp tooltip bằng WGC theo HWND game. Tool không ẩn mình, không đưa game lên trước, bỏ **Tự nhường chuột**.
- Khi chế độ đang bật, các nút **`Test đọc`**, **`Test mở Đúc lại`**, **`Test Click`** chạy ngầm, mỗi nút gắn hook rồi gỡ khi xong. Thử theo thứ tự đó trước khi chạy F5. Lưu ý **`Test Click`** bấm Rèn lại thật một lần nếu món chưa đạt, như khi tắt chế độ.
- Khi game không nhận một bước ngầm, tool dừng thay vì tẩy mù:
  - Trước mỗi lần đọc, chuột ảo đứng ở nút Rèn lại để chụp ảnh nền, rồi mới rê vào ô món. Rê 3 lần mà tooltip không đổi thì tool dừng và không bấm Rèn lại nữa.
  - Click ngầm Rèn lại 3 lần liền mà OPT đọc được không đổi thì tool dừng (game có thể không nhận click, đang hiện hộp xác nhận hoặc hết nguyên liệu).
  - Bấm một bước mở bảng mà game không mở thì tool dừng ngay ở bước đó, không bấm bước sau và không bấm Rèn lại.
  - Câu lỗi ghi rõ **chuột ảo của tool** hay **chuột thật** đã bấm, và game đã gửi yêu cầu rèn lên máy chủ hay chưa.
  - Chuột thật nằm trên cửa sổ game thì tool tạm không rê/đọc/bấm Rèn lại cho tới khi chuột rời đi.
- Chế độ này dùng chung một phiên hook với Túi B: đang chạy F7 không chiếm chuột thì không bấm thử/chạy được Tứ Linh không chiếm chuột, và ngược lại.

---

## 5. Hướng dẫn Tab 3: Tẩy Luyện Vũ Khí (`F9` / `F10`)

1. Bấm **`Làm mới`** ở ô **`Cửa sổ game:`** và chọn đúng cửa sổ `LouLx Game - VN - ...`.
2. Bấm **`Chọn điểm`** cho **`Nút Tẩy Luyện`** và **`Chọn điểm rê`** ở giữa biểu tượng vũ khí. Không bắt buộc vẽ vùng OPT.
   - Với bản game đã hỗ trợ, tool hỏi thẳng game khung bảng thuộc tính mỗi lần đọc. Bản game khác thì tool tự tìm khối OPT trên ảnh. Log ghi SHA-256 của bản game đang chạy.
   - Khi game hiện thêm bảng so sánh với đồ đang mặc, tool chỉ lấy bảng của món đang rê. Bản game chưa hỗ trợ thì không phân biệt được hai bảng: tab Vũ Khí dừng và báo rõ, không đoán.
   - Chỉ khi hai cách trên không được mới cần **`Vẽ vùng`**: tool rê cho bảng hiện ra, chụp khung game, bạn kéo khung quanh bảng, xem phần cắt và các dòng OPT rồi mới lưu. Vùng cắt mất chữ thì không lưu được.
   - Khi bảng **Nâng cấp trang bị > Thần Khí > Đúc lại** đang mở, tool lấy nút Đúc lại và ô vũ khí từ game nên không cần chọn điểm và không phụ thuộc cỡ cửa sổ. Trước mỗi lần bấm tool hỏi lại game: bảng đóng, đổi chỗ hoặc nút bị che thì dừng, không bấm. Nếu bạn đã chọn một nút khác ở đúng cỡ cửa sổ này thì tool cũng dừng để hỏi lại.
   - Đổi kích thước cửa sổ game thì phải chọn lại nút, điểm rê và vùng đã vẽ. Tool dừng và báo, không tự đoán. Chỉ dời cửa sổ thì không cần.
3. Bấm **`Test đọc`** để kiểm tra độ chính xác.
4. Cài điều kiện dòng mong muốn ở Mục 2 → bấm **`BẮT ĐẦU (F9)`** (`F10` hoặc `ESC` để dừng).

### Chụp ảnh xác nhận khi game bị che

- WGC cần Python 3.11 trở lên, Windows 10 phiên bản 2004 trở lên hoặc Windows 11, và GPU hỗ trợ WGC. Cài thêm `python -m pip install -r requirements-wgc.txt` bằng Python dùng để chạy tool.
- Trong tab **Vũ Khí**, bấm **Làm mới**, chọn đúng cửa sổ game có `[ID:…]`, rồi chọn **Windows Graphics Capture (HWND)** ở **Chụp ảnh xác nhận** (máy mới đã chọn sẵn). Tuỳ chọn này được lưu cho **Test đọc** và **F9**. Chọn **Màn hình (tiền cảnh)** nếu máy không chụp được bằng WGC.
- Để thử khi game bị che, giữ game ở chế độ cửa sổ, chọn **Rê ngầm**, che vùng quét bằng cửa sổ khác rồi bấm **Test đọc**. Mở **Xem ảnh gốc và khung quét** và kiểm tra ảnh thuộc đúng cửa sổ, đủ 5 OPT và dòng kỹ năng. Game cần tiếp tục dựng ảnh và nhận rê ngầm để hiện tooltip. Test đọc chỉ thử rê và đọc bằng Frida.
- Trước khi thử, mở đúng mục **Tẩy Luyện**, chọn điểm rê ở tâm biểu tượng vũ khí, chọn vùng chứa đủ 5 OPT và dòng kỹ năng, rồi để tooltip đóng. Với **WGC + Rê ngầm**, tool chụp trước khi gửi và kiểm tra tooltip ở hai frame mới sau khi gửi. Nhật ký báo riêng việc gửi thông điệp và việc xác nhận tooltip. Nếu báo **Win32 5 (Access denied)**, kiểm tra tool và game đang chạy ở mức quyền nào. Tool dừng ở lỗi gửi và giữ nguyên quyền đang chạy.
- Để đối chiếu khi game ở tiền cảnh, mở lại tool bằng `run_tool_admin.bat` nếu cần, chọn đúng cửa sổ game, rồi bấm **Test đọc rê ngầm (tiền cảnh)** một lần. Tool yêu cầu Windows đưa game lên trước, dùng WGC và chạy cùng đường rê sáu bước bằng thông điệp cửa sổ. Để con trỏ thật cách xa biểu tượng và giữ game ở tiền cảnh trong lúc thử. Xem các dòng `[Test đọc tiền cảnh]` trong nhật ký để biết số bước gửi và kết quả tooltip.
- Với WGC, rê hoặc click bằng chuột thật vẫn cần game ở tiền cảnh và điểm thao tác phải nhìn thấy. Khi dùng F9, tool kiểm tra lại tooltip từ frame mới trước mỗi lần bấm. Nếu ảnh đen, frame không cập nhật, cửa sổ bị thu nhỏ, mất hoặc đổi khung, hay tooltip thiếu hoặc đổi, hãy xem thông báo dừng và chạy lại Test đọc.

### Chọn Kiểu rê nào (máy mới)

- Máy chưa có `config.json` dùng sẵn **Windows Graphics Capture**. Lần đầu bấm **Test đọc** hoặc **F9**, tool hỏi có bật **Rê ảo** không và nêu rủi ro gắn Frida. Bấm **No** thì dùng **Rê ngầm**. Tool không bao giờ tự bật Rê ảo.
- **Rê ngầm** chỉ gửi `WM_MOUSEMOVE`, còn game hỏi vị trí chuột thật mỗi khung hình. Chuột thật nằm trong cửa sổ game thì tooltip không mở/tắt theo tool. Vì vậy tool chờ chuột thật ra ngoài cửa sổ game tối đa 10 giây rồi dừng, không bấm tẩy.
- **Rê ảo** cho phép để yên chuột thật trong game. Chuột thật di chuyển trong game lúc đang đọc thì lần đọc đó bị bỏ và rê lại.
- Tool tự tìm khối OPT xanh trong cả cửa sổ game để biết tooltip đang hiện hay đã tắt, nên không cần vẽ vùng OPT. Ở kiểu chụp **Màn hình**, nếu có cửa sổ khác che game thì tool chỉ nhìn vùng đã vẽ.
- Khi đọc thiếu, nhật ký ghi thiếu phần nào (ví dụ `OPT xanh mới có 4/5`, `thiếu dòng kỹ năng`), vài chuỗi tooltip gần nhất và chuột thật ở đâu. Chữ chat không được ghi, chỉ đếm số chuỗi.

### Rê ảo (hook, thử nghiệm)

> **Rủi ro tài khoản:** thư mục game có kèm phần mềm chống hack **Perfect Protector** (`bin\pp`). Rê ảo gắn Frida vào tiến trình `xajh.exe`, nên có thể bị phát hiện, làm game thoát hoặc khóa tài khoản. Chỉ dùng trên game/server bạn tự quản lý. Tool không né hay che giấu gì. Nếu bị chặn, tool báo lỗi và trả về kiểu rê cũ.

- Kiểu này mặc định **tắt**. Khi bật, game đọc vị trí chuột do tool đặt thay cho chuột thật: tool hook `user32!GetCursorPos`, `GetActiveWindow` và `GetFocus` trong game, rồi gửi `WM_MOUSEMOVE` tại cùng điểm rê. Chuột thật đứng yên.
- Cài thêm Frida bằng chính Python dùng để chạy tool: `python -m pip install -r requirements-hook.txt`. Python 64-bit cài Frida 64-bit vẫn gắn được game 32-bit. Không cần cài Python 32-bit.
- Mở tool bằng `run_tool_admin.bat`. Chọn đúng cửa sổ game, chọn điểm rê và vùng quét như bình thường, rồi bấm **Test rê ảo (hook, không bấm tẩy)**. Nút này chỉ gắn hook, rê một lần, đọc bằng Frida rồi gỡ hook. Nút không bấm tẩy và không đổi kiểu rê đã lưu.
- Để dùng với F9, chọn **Rê ảo (hook, thử nghiệm)** ở **Kiểu rê** và đọc kỹ cảnh báo. Hook chỉ gắn khi bắt đầu F9. Tool gỡ hook khi lượt chạy kết thúc, khi bấm dừng, khi đổi sang kiểu rê khác hoặc khi đóng tool. Vị trí giả tự hết hạn sau 15 giây nếu tool bị treo.
- Trong nhật ký, xem các dòng:
  - `Rê ảo: đã gắn vào PID=… (…xajh.exe, 32-bit), hook user32!GetCursorPos, …` cho biết tool đã gắn vào tiến trình nào.
  - `Rê ảo: điểm tool=…, client game=…, GetCursorPos trả=…` ghi tọa độ ở mỗi lần rê. Số lần `game đã gọi GetCursorPos giả` bằng 0 nghĩa là game không hỏi vị trí chuột qua hàm này.
  - `Rê ảo: đã gỡ hook khỏi PID=…` cho biết hook đã gỡ. Dòng này ghi tổng số lần game nhận tọa độ giả.
  - `Gắn hook vào … thất bại: …` nghĩa là gắn hook không thành công, ví dụ thiếu quyền Admin, game đã đóng hoặc bị chặn. Tool trả **Kiểu rê** về kiểu trước đó.

---

## 6. Lưu ý & Xử lý lỗi thường gặp

- **Mở `run_tool_admin.bat` nhưng game không nhận click:**
  - Chắc chắn bạn đã bấm **Yes** ở hộp thoại UAC (góc trên bên phải tool phải hiện xanh **`✔ Đang chạy quyền Admin`**).
- **Báo "Frida không bắt được tooltip đủ dòng" hoặc "unable to allocate target memory":**
  - Mở tool bằng `run_tool_admin.bat` (cần quyền Admin). Nếu vẫn báo thiếu bộ nhớ, khởi động lại game rồi chạy lại. Tool luôn dừng, không hủy/tẩy/rèn khi đọc chưa chắc.
- **Túi B đang đọc bằng OCR (đã bỏ tick Frida) mà tooltip hiện chậm:**
  - Tăng **`Đợi tooltip(s)`** ở Túi B lên khoảng `0.6s – 1.1s`.
- **Hủy đồ rác bằng `Nhấn Enter` không ăn ở một số bản game:**
  - Bấm **`Chọn điểm`** ở dòng **`Nút Xác nhận hủy:`** (Tab 1, Mục 2) rồi chấm thẳng vào nút **`✔ Xác nhận`** trên hộp thoại hỏi hủy — tool sẽ click trực tiếp vào nút đó.
- **Đang chạy mà không dừng được:**
  - Nhấn phím **`ESC`** trên bàn phím để dừng khẩn cấp mọi tab ngay lập tức.
- **Ảnh chụp các món đồ ngon / Tứ Linh đã trúng:**
  - Được tự động lưu trong thư mục `auto_tay_luyen/matches/` để bạn xem lại bất cứ lúc nào.
