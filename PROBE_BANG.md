# Dò bảng thuộc tính, nút và ô đặt món (chỉ đọc)

Bản dò không click, không gõ phím, không di chuột, không ghi bộ nhớ game. Chủ tự mở bảng và tự rê chuột.

1. Đóng tool auto. Mở game **TNGH_FREE**.
2. Nhấp đúp **DoBang32.bat**, gõ số của cửa sổ game rồi Enter.
3. Trong 4 phút, làm các việc sau, mỗi món rê yên khoảng 2 giây:
   - Mở bảng tẩy **vũ khí**, đặt vũ khí vào ô, rê vào vũ khí trong ô đó.
   - Mở **Nâng cấp trang bị > Truyền Kỳ > Đúc lại**, rê vào món trong ô đặt món, rồi rê từng món Tứ Linh ở hàng trên.
   - Mở **Túi B**, rê một món nhiều dòng OPT và một món ít dòng.
   - Đổi cỡ cửa sổ game (thu nhỏ rồi phóng to) và rê lại vũ khí.
4. Xong sớm thì bấm **Ctrl+C**. Gửi cả thư mục mới nhất trong **logs\DoBang32** (tệp `bang.jsonl` và các ảnh PNG).

Mỗi lần thấy bảng, cửa sổ đen in một dòng `✔ Bảng thuộc tính tại ...`. Trong ảnh PNG, khung hồng phải ôm khít bảng.
Không thấy dòng nào thì vẫn gửi thư mục đó.

Log ghi tên và khung các hộp đang mở, khung bảng, dòng OPT và kỹ năng. Dòng khác của món chỉ ghi hình dạng
(`xxx: 00`), chat không được ghi. Ảnh PNG chụp cả cửa sổ game nên có thể thấy khung chat.

## Bằng chứng tĩnh

Đúng tệp TNGH_FREE (SHA-256 c6d8bec4…). Bản khác bị từ chối trước khi gắn Frida, SHA-256 của nó được ghi vào log.

| Thứ cần tìm | Nơi đọc |
| --- | --- |
| Khung bảng thuộc tính | AUIManager::RenderHint 0xaa0c10, điểm 0xaa1820 ngay trước lệnh vẽ khung: x, y, rộng, cao |
| Chữ của bảng | Cùng điểm đó, đúng chuỗi game sắp vẽ |
| Món đang rê | manager + 0x2c4 là control đang được rê, control + 0x10 là hộp chứa nó |
| Đang hiện hay không | Điểm 0xaa1820 chỉ chạy trong khung hình có vẽ bảng |
| Đúc lại Truyền Kỳ | Win_EquipServ_LegendRebuild: nút Btn_Confirm, ô Img_Equip |
| Đúc lại Thần Khí | Win_EquipServ_ArtifactRebuild: nút Btn_Confirm, ô Img_Equip |

Đoạn mã 0xaa17a0..0xaa182b đã chạy thử trong một tiến trình 32-bit tự tạo và đọc đúng cả khung lẫn chữ. Chưa chạy trên game thật.
