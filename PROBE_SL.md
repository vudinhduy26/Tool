# Thử SL 32 trên hộp Mua đã mở

1. Đóng tool auto. Trong game tự mở hộp **Mua thương thành**. **Không nhấn Enter, F7 hay Mua.**
2. Nhấp đúp **ThuSL32.bat**, gõ số của cửa sổ **TNGH_FREE** đang mở hộp Mua rồi Enter.
   Không cần đưa chuột vào ô. Bỏ trống rồi Enter để dừng.
3. Giữ nguyên SL. Nếu bản dò báo dừng, gửi log luôn, **không thử lại**.
   Chỉ khi thấy **ĐÃ NHẬN Ô** mới tự click ô SL, xóa trống rồi nhập **10 → 100 → 1001 → 10**.
   Giữ mỗi số và mỗi lần trống khoảng 3 giây. Không kéo hộp Mua hay di chuyển cửa sổ game.
4. Đợi 45 giây hoặc nhấn **Ctrl+C trong cửa sổ dò**. Sau **ĐÃ DỪNG** mới tự đóng hộp Mua.
   Gửi tệp mới nhất ở **logs\ThuSL32\SL32_*.jsonl** và thứ tự số nhìn thấy.

Nếu Windows báo chặn và game chạy với quyền Admin, có thể cần mở launcher cùng mức quyền.
Launcher không tự nâng quyền, không cài thêm, không đăng ký F7, không gửi phím hay click.
Agent tự tháo hook sau 47 giây nếu chương trình bị ngắt.

## Cách nhận đúng ô

Tra tĩnh trong đúng tệp TNGH_FREE (SHA-256 c6d8bec4…) và interfaces.pck đi kèm:

| Dấu hiệu | Giá trị |
| --- | --- |
| Lớp hộp Mua (RTTI) | vtable 0xe8752c = CDlgQshopCheckSingle |
| Ô do chính lớp này lưu | dialog+0x294 = GetDlgItem("Edt_InputNum") |
| Đang hiện | dialog+0x94 và ô+0x78 cùng bằng 1 |
| Bố cục QshopCheckSingle.xml | hộp 350×200, EDIT duy nhất Edt_InputNum tại (95, 97) cỡ 56×24 |
| Tỷ lệ giao diện | manager+0x2fc × dialog+0x98, tọa độ thật phải khớp bố cục × tỷ lệ |

Phải khớp tất cả. Python yêu cầu cùng một ô qua hai đợt liên tiếp và nằm trọn trong vùng game,
rồi mới gọi arm để agent đọc chữ của đúng ô đó. Dừng khi có hai ứng viên, ô đổi vị trí, hộp đóng,
đổi PID, DPI hoặc cửa sổ. Bản TNGH chưa đối chiếu nên dừng trước khi gắn Frida.

Chữ đọc tại ô+0xb8, độ dài tại con trỏ trừ 8. Hàm GetText của ô ghi lại chuỗi này, và hộp Mua
gọi GetText khi tính lại tổng tiền. Chỉ xuất trống, 1, 10, 100, 1001. Không ghi tên cửa sổ hay ô khác.

## Vì sao các lượt trước sai

- 10:33, điểm (28, 4): QShop là cửa hàng chính, không phải hộp Mua. Ô khớp có gốc (0, 0), trùng
  Control_Edt_BackMain trong QShop.xml, tấm nền chỉ đọc 836×576 luôn trống. Bộ lọc cũ cho phép lớp
  QShop và chỉ so góc trên trái nên nhận nhầm.
- 10:40, điểm (493, 308): đúng hộp Mua, nhưng lớp này không có trong danh sách cũ nên bị loại.
- Điểm (28, 4) là vị trí con trỏ Windows trả về khi đếm hết 8 giây; phép đổi DPI đúng. Log không ghi
  ai đưa con trỏ tới đó. Game có gọi SetCursorPos, nên không thể kết luận do người dùng.
  Bản hiện tại không dùng vị trí chuột.

## Đọc log

calls → editHits → popupHits → spotHits: số lần Render, đúng loại ô, thuộc hộp Mua, đúng ô SL.
mismatch chỉ chứa số đo của hộp Mua khi sai bố cục. accepted và center_px là ô được duyệt và tâm
theo pixel vùng game. focus cho biết hộp đang trỏ tiêu điểm vào ô.

**Đã xác minh trong game** (23/12 10:56, TNGH_FREE): tâm ô (730, 460) px, 136 mẫu trong 16,9 giây, đọc đúng
từng lần gõ và xóa 1, 10, trống, 100, 1001. Phần đọc nằm ở quantity_source.py, dùng chung với F7 và
Thử nhập SL. Bản game khác vẫn chưa được hỗ trợ.
