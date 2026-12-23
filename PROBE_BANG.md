# Dò bảng thuộc tính của món (chỉ đọc)

Bản dò không click, không gõ phím. Nó gắn Frida vào game giống tool auto và gỡ ra khi xong.

> **Bản dò giả vị trí chuột.** Khi chuột thật ở ngoài cửa sổ game, bản dò dùng Rê ảo: game tưởng chuột đang ở ô món, còn
> chuột thật của bạn không di chuyển. Đưa chuột thật vào game là nó ngừng giả ngay. Không muốn dùng thì chạy
> `DoBang32.bat --chuot-that`, khi đó bạn tự rê từng món.

1. Đóng tool auto. Mở game **TNGH_FREE** ở chế độ cửa sổ.
2. Nhấp đúp **DoBang32.bat** (game mở bằng quyền Admin thì bấm chuột phải, chọn **Run as administrator**), gõ số của cửa sổ game rồi Enter. Để chuột trên cửa sổ đen.
3. Làm theo danh sách trên cửa sổ đen, thứ tự nào cũng được. Bước xong thì có dấu `[X]`:
   - Mở bảng **Tẩy Luyện**, đặt vũ khí vào ô.
   - Mở **Nâng cấp trang bị > Truyền Kỳ > Đúc lại**, đặt món Tứ Linh vào ô.
   - Mở **Túi B** hoặc **Túi Đế Vương** có món nhiều dòng OPT.
   - **Đổi cỡ cửa sổ** game khi một trong các bảng trên còn mở.
   - **Đối chiếu chuột thật:** tự rê vào một món bản dò vừa đọc, giữ yên 3 giây.
4. Sau mỗi việc, đưa chuột ra cửa sổ đen để bản dò tự rê. Đừng bấm chuột trong game lúc nó đang rê.
5. Hiện **ĐỦ DỮ LIỆU** là xong, bản dò tự gỡ hook và dừng. Quá 10 phút cũng tự dừng. Muốn dừng sớm bấm **Ctrl+C**.
6. Gửi cả thư mục mới nhất trong **logs\DoBang32** (tệp `bang.jsonl` và các ảnh PNG).

Trong ảnh: khung hồng phải ôm khít bảng của món, khung xanh là phần chữ thuộc tính, khung vàng là bảng so sánh với đồ
đang mặc, dấu cộng trắng là chỗ rê. Ảnh chụp cả cửa sổ game nên có thể thấy khung chat.
Log ghi tên và khung các hộp, dòng OPT và kỹ năng. Dòng khác chỉ ghi hình dạng (`xxx: 00`), không ghi chat.

## Bằng chứng

Đúng tệp TNGH_FREE (SHA-256 c6d8bec4…). Bản khác bị từ chối trước khi gắn Frida, SHA-256 của nó được ghi vào log.

| Thứ cần tìm | Nơi đọc |
| --- | --- |
| Bảng của món | Win_HintBoard, lớp CDlgCursorHint (kế thừa CDlgHintBoard) |
| Bảng so sánh với đồ đang mặc | Win_HintCompare, cùng lớp, chữ được dựng SAU bảng của món |
| Đang hiện hay không | Game gọi hàm vẽ 0x5b1170 cho hộp đó trong khung hình này. Có tên trong danh sách hộp KHÔNG có nghĩa là đang hiện: cờ hiện luôn bằng 1 |
| Khung bảng | hộp + 0x9c (x, y), + 0xa4 (rộng, cao). Chiều cao được tính lại theo số dòng mỗi lần dựng (0x5b636f) |
| Chữ của món | mảng 30 chuỗi tại hộp + 0x390; phần 11 đổ vào Txt_EquipStrengthen |
| Món đang rê | manager + 0x2c4 là control đang được rê, control + 0x10 là hộp chứa nó |
| Gợi ý chữ ngắn (ví dụ ô khóa) | AUIManager::RenderHint, đường vẽ khác, bản dò không lấy |

Log 23/12 21:59 của chủ: Win_HintBoard có mặt ở mọi bản ghi, còn điểm dò cũ 0xaa1820 chỉ bắt được một gợi ý 8 ký tự.
Đoạn mã 0x5b1170 đã chạy thử trong một tiến trình 32-bit tự tạo và đọc đúng. Chưa chạy trên game thật.
