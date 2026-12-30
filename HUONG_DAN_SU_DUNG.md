# HƯỚNG DẪN SỬ DỤNG TOOL AUTO TIẾU NGẠO GIANG HỒ (TNGH)

Tool hỗ trợ tự động bằng nhận diện hình ảnh và đọc chữ tooltip qua hook **Frida chỉ đọc** (Túi B, Tứ Linh, Vũ Khí; RapidOCR chỉ còn dùng ở Túi B cho dòng 'Dùng', và ô số lượng khi mua nếu đã tắt Frida), **không sửa bộ nhớ game**, gồm 3 tính năng chính:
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
  - Mỗi dòng chỉ khớp đúng OPT mang tên đó, ở cả ba tab: `Cương Trực` không tính `Tỷ lệ nhân vật Cương Trực`, `Kháng Thổ` không tính `Giảm kháng Thổ`. Gõ đủ tên OPT; không phân biệt chữ hoa và khoảng trắng.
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

### Hủy nhanh theo tín hiệu game

- Ô tick **`Hủy nhanh theo tín hiệu game (bỏ tick = tốc độ cũ)`** ở phần tốc độ của Túi B, mặc định bật. Cần bật **Không chiếm chuột**, **Đọc tooltip bằng Frida**, **Tự tìm nút và ô bằng Frida** và cách hủy `bấm món → bấm nút Hủy → Enter`; thiếu một điều kiện thì tool tự dùng tốc độ cũ và ghi lý do vào log.
- Tool vẫn rê, đọc đủ 4 OPT và kỹ năng của từng món, chuyển món đạt vào Túi Đế Vương, hủy món không đạt, sắp xếp túi giữa các lượt. Khác tốc độ cũ ở chỗ mỗi lần bấm chờ đúng tín hiệu của game thay vì chờ cố định: chuột cầm đúng món của ô ngay trước khi bấm nút Hủy, hộp hỏi hủy hiện ra sau cú bấm đó và hỏi về đúng ô, đúng túi, đúng tên món thì mới Enter, rồi chờ hộp đóng. Game chậm thì tool chờ, quá lâu hoặc không chắc thì dừng và ghi vào log các trạng thái ngay trước đó (dòng `Trước khi dừng:`).
- Lúc bắt đầu F7 hoặc quét thử mà trong game còn hộp hỏi hủy hoặc còn món trên chuột, tool báo ngay và không rê. Hãy bấm nút **Hủy** trong hộp hỏi (bấm **Xác nhận** là món bị hủy), đặt món về túi, rồi chạy lại.
- Game bỏ qua một lệnh Hủy trong lúc chạy nhanh thì phần còn lại của lần chạy đó tự về tốc độ cũ.
- Log ghi thời gian từng bước của mỗi món và tổng thời gian mỗi lượt (dòng `Thời gian:`).

### Lọc loạt (đang thử)

- Ô tick **`Lọc loạt: đọc cả lưới từ bộ nhớ`** nằm dưới ô Hủy nhanh, mặc định tắt. Cần Hủy nhanh đang dùng được và cách sang trang `Bấm Sắp xếp dồn đồ`.
- Mỗi lượt 35 ô: đọc OPT, kỹ năng và tên mọi món từ bộ nhớ game (chỉ đọc), lọc hết, cất mọi món đạt vào Túi Đế Vương trước, rồi mới hủy loạt món không đạt, chờ món biến mất, sắp xếp, sang lượt sau.
- Dòng gốc của món (VD Sinh Lực, Nội Lực giống nhau ở mọi món cùng loại) không được tính là OPT khớp.
- Mỗi lần chạy tool vẫn rê để so với bảng thật: món đầu tiên của mỗi loại, món có kỹ năng chưa biết tên, và mọi món đạt trước khi cất. Lệch ở bất kỳ món nào thì tool thôi dùng bộ nhớ, chưa đụng món nào ở lượt đó, và rê từng món như trước cho tới hết lần chạy (dòng `Thôi dùng bộ nhớ`).
- Ngay trước khi nhấc từng món, tool đọc lại đúng ô đó: món đã đổi thì không hủy. Hộp hỏi hủy vẫn phải đúng ô, đúng túi, đúng tên mới Enter.
- Đủ số **`Lấy`** của một món trong hàng đợi thì tool chuyển sang món kế, lọc nốt đồ cũ trong túi (vẫn đọc từng món, món đạt thêm vẫn cất) rồi mới mua. Món đạt thêm không tính cho món kế. Túi Đế Vương hết chỗ lúc này thì món đạt nằm yên trong Túi B, tool dọn hết món rác rồi dừng, không mua thêm. Hủy nhanh không kèm lọc loạt cũng làm như vậy; chỉ tốc độ cũ còn dọn đồ thừa mà không đọc.
- Món không đủ 4 OPT và 1 kỹ năng, không phải trang bị hoặc đọc không chắc thì để yên trong túi, log ghi lý do. Khi trên lưới chỉ còn các món này thì tool dừng.
- So bộ nhớ với bảng thật mà không hủy gì: tắt tool, mở Túi B, bấm đúp `ChayDoOPT.bat` trong gói EXE.

### Tự phục hồi khi trục trặc (khi bật Không chiếm chuột, Đọc tooltip bằng Frida và Tự tìm nút bằng Frida)

- **Mua:** trước khi bấm Mua, tool tự đóng hộp Mua còn sót, kiểm Shop J, tên món, số ô trống, gõ từng chữ số và chờ thấy số đó trong ô. Sai hoặc thiếu thì xóa rồi gõ lại; vẫn sai thì đóng hộp và làm lại từ đầu, tối đa 3 vòng. Nút Mua chỉ bấm **một lần** mỗi đợt, khi số đang đúng, rồi chờ `Dùng` tăng đúng số tối đa 20 giây. Không rõ mua được chưa thì tool dừng và báo, không bấm lại; hãy xem túi và Nguyên Bảo trước khi chạy tiếp.
- **Cửa sổ game bị thu nhỏ hoặc ẩn:** tool tạm dừng, chờ tối đa 120 giây cho cửa sổ hiện lại rồi kiểm lại và làm tiếp. Không cần đưa game lên trước. Nếu phải dừng khi đang cầm món mà chưa bấm nút Hủy, tool đặt món về đúng ô cũ khi chắc chắn, không chắc thì báo.
- **Game khựng (cửa sổ vẫn hiện mà game không vẽ khung hình nào quá 1 giây):** tool không bấm gì, chờ tối đa 30 giây cho game vẽ lại, đọc lại trạng thái thật trong game rồi mới làm tiếp. Tool không bấm lại nút Hủy hay Enter khi game chưa nhận cú trước, và không bao giờ bấm Mua lần hai. Log ghi thời gian khựng và mức CPU của máy lúc đó. Máy đang chạy việc nặng khác thì game dễ khựng hơn.
- **Lần chạy trước dừng khi chuột còn cầm món do tool nhấc:** bấm F7 lại thì tool tự đặt món về đúng ô cũ, nếu vẫn đúng món đó, đúng game đó và chưa tắt tool. Còn hộp hỏi hủy đang mở thì tool vẫn báo để bạn tự bấm nút Hủy trong hộp.
- **Game không cho nhấc món:** tool rê ra, nghỉ, rê lại, kiểm đúng món rồi bấm lại, tối đa 4 lần. Vẫn không được thì để món lại, làm các món khác, thử lại sau khi Sắp xếp; chỉ dừng khi không còn món nào làm được.
- **Đưa chuột vào game lúc tool đang chạy:** tool chờ chuột ra ngoài rồi làm tiếp. Nếu lúc đó tool đang cầm món mà bạn bấm chuột phải trong game thì game bỏ món về ô cũ; tool chờ một giây, kiểm lại đúng món đó rồi làm lại, tối đa 3 lần, sau đó để món lại và làm món khác. Game đang hiện hộp hỏi hoặc chuột đang cầm món khác thì tool vẫn dừng.
- **Chơi game khác cùng lúc:** trong lúc tool chạy, phím và nút chuột thật đang giữ được báo cho riêng game này là không nhấn, và trả lại ngay khi tool dừng.
- **Biểu tượng của game che ô hoặc nút:** tool bấm vào phần không bị che; che kín thì để món đó lại hoặc chờ, log ghi tên hộp che. Tool không bấm vào biểu tượng đó. Ảnh thấy có hình mà bộ nhớ túi nói ô trống (cần bật Lọc loạt) thì coi là ô trống và lưu ảnh lưới `logs/tui_b_luoi_*.png`.
- Mỗi lần trục trặc log có dòng `Chẩn đoán:` (phím đang giữ, game có ở tiền cảnh không, số thông điệp game nhận, nhịp khung hình). Log không ghi tên cửa sổ khác hay chữ đang gõ.

---

## 4. Hướng dẫn Tab 2: Tẩy Luyện Tứ Linh (`F5` / `F6`)

> **Đọc bằng Frida:** tab Tứ Linh và Vũ Khí đọc OPT và kỹ năng từ chuỗi chữ của game qua hook Frida chỉ đọc, không dùng OCR. Cần mở tool bằng quyền Admin. Đọc thiếu, ra kết quả cũ sau khi bấm, mất hook hoặc sai PID thì tool dừng, không bấm tiếp.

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

---

## 5. Hướng dẫn Tab 3: Tẩy Luyện Vũ Khí (`F9` / `F10`)

1. Bấm **`Làm mới`** ở ô **`Cửa sổ game:`** và chọn đúng cửa sổ `LouLx Game - VN - ...`.
2. Bấm **`Chọn điểm`** cho **`Nút Tẩy Luyện`** và **`Chọn điểm rê`** ở giữa biểu tượng vũ khí. Không bắt buộc vẽ vùng OPT.
   - Với bản game đã hỗ trợ, tool hỏi thẳng game khung bảng thuộc tính mỗi lần đọc. Bản game khác thì tool tự tìm khối OPT trên ảnh. Log ghi SHA-256 của bản game đang chạy.
   - Khi game hiện thêm bảng so sánh với đồ đang mặc, tool chỉ lấy bảng của món đang rê. Bản game chưa hỗ trợ thì không phân biệt được hai bảng: tab Vũ Khí dừng và báo rõ, không đoán.
   - Chỉ khi hai cách trên không được mới cần **`Vẽ vùng`**: tool rê cho bảng hiện ra, chụp khung game, bạn kéo khung quanh bảng, xem phần cắt và các dòng OPT rồi mới lưu. Vùng cắt mất chữ thì không lưu được.
   - Khi bảng **Nâng cấp trang bị > Thần Khí > Đúc lại** đang mở, tool lấy nút Đúc lại và ô vũ khí từ game nên không cần chọn điểm và không phụ thuộc cỡ cửa sổ. Trước mỗi lần bấm tool hỏi lại game: bảng đóng, đổi chỗ hoặc nút bị che thì dừng, không bấm. Nếu bạn đã chọn một nút khác ở đúng cỡ cửa sổ này thì tool cũng dừng để hỏi lại.
   - **Tẩy nhanh (thử nghiệm)**, trong *Nâng cao • Tốc độ và chuột*, mặc định tắt. Cần Rê ảo, Click ngầm, WGC và bảng Đúc lại Thần Khí đang mở; thiếu thứ nào thì tool ghi lý do và chạy cách thường. Khi bật:
     - Tool đọc OPT và kỹ năng của món trong ô Đúc lại từ bộ nhớ game (chỉ đọc), và chỉ tin sau khi đã khớp với bảng thật. Loại món, OPT hoặc kỹ năng gặp lần đầu vẫn phải rê, nên lúc mới chạy sẽ chậm hơn rồi nhanh dần.
     - Món đạt luôn được rê để so với bảng thật rồi mới báo trúng. Bộ nhớ lệch bảng một lần thì tool chỉ dùng cách rê tới hết lượt chạy.
     - Kết quả giống hệt trước khi bấm, món bị đổi, bảng đóng hoặc nút bị che thì vẫn dừng, không bấm tiếp.
     - Game bỏ lỡ cú bấm thì tool tự bấm lại, tối đa 2 lần cho một lần tẩy và không tính vào số lần tẩy tối đa. Chỉ bấm lại khi game chưa gửi yêu cầu tẩy nào lên máy chủ, món còn y nguyên cả trong bộ nhớ lẫn trên bảng vừa rê, không có hộp mới hiện và còn đủ nguyên liệu. Game đã gửi yêu cầu mà chưa có kết quả thì dừng, vì bấm nữa có thể thành hai lần tẩy.
     - `Test đọc` khi đang bật ô này sẽ ghi thêm vào log bộ nhớ khớp hay lệch bảng thật, không bấm gì.
   - Log có dòng `Đo thời gian` sau mỗi 50 lần tẩy và lúc dừng: số giây mỗi lần và thời gian từng bước, ở cả hai cách.
   - Đổi kích thước cửa sổ game thì phải chọn lại nút, điểm rê và vùng đã vẽ. Tool dừng và báo, không tự đoán. Chỉ dời cửa sổ thì không cần.
3. Bấm **`Test đọc`** để kiểm tra độ chính xác.
   - Máy mới: tool hỏi có bật **Rê ảo** không. Nên chọn **Yes** nếu chấp nhận rủi ro gắn Frida. Chọn **No** (Rê ngầm) thì khi chạy phải để chuột thật **ngoài** cửa sổ game.
4. Cài điều kiện dòng mong muốn ở Mục 2 → bấm **`BẮT ĐẦU (F9)`** (`F10` hoặc `ESC` để dừng).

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
