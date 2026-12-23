# Dò ô SL Túi B không mua

Bản dò chạy riêng, không có F7, không gửi phím hay click và không gọi hàm game.
Đóng tool auto trước khi thử. Chỉ thử khi có thể tự mở popup mà không giao dịch.

1. Mở popup mua Túi B. Chạy lệnh dưới đây trong PowerShell, thay 1234 bằng PID game.
2. Trong 6 giây đưa chuột vào giữa ô SL. Không di chuyển cửa sổ hoặc đổi kích thước.
3. Trong 45 giây ghi mẫu, tự click ô, xóa trống, nhập lần lượt 10, 100, 1001, 10.
   Xóa sạch giữa các lần và giữ mỗi trạng thái khoảng 3 giây. Không dùng Enter, Mua hay Hủy.
   Cuối cùng chuyển focus ra khỏi game vài giây rồi quay lại.
4. Gửi log và thứ tự giá trị thực nhìn thấy, thời điểm chuyển focus. Nếu game tự điền lại số
   khi xóa hoặc không cho nhập 1001, ghi đúng hiện tượng. Dừng nếu gặp lỗi quyền truy cập.
   Không chạy F7 để kiểm tra.

    python -X utf8 probe_quantity.py 1234 | Tee-Object qty-probe.log

## Bằng chứng và giới hạn

Chỉ hỗ trợ bản x86 có SHA-256 ghi ở probe_quantity.py. Từ RTTI AUIEditBox,
vtable RVA 0x10856dc, slot 8 trỏ tới Render RVA 0xbab100 có tham chiếu thông báo lỗi
AUIEditBox::Render(). Hàm tính vị trí 0xb84b10 cộng tọa độ ô với vị trí dialog.
Hàm 0xb85fc0 so sánh từng ký tự 16 bit với chuỗi tại +0xb8. Hàm 0xbafcf0
đọc độ dài tại con trỏ chuỗi trừ 8. Đây là ứng viên, chưa biết có cập nhật theo mỗi lần gõ.

Bản dò chỉ xuất chuỗi số hoặc rỗng gần điểm đã chỉ. Mỗi 250 ms lấy tối đa hai lần Render
gần nhất của mỗi đối tượng rồi xóa mẫu. calls/errors là bộ đếm tích lũy.
samples rỗng nghĩa là thiếu mẫu. Chỉ text="" có độ dài 0 và ký tự kết thúc mới là ứng viên trống.
key là cặp địa chỉ dialog/ô, type là lớp dialog, refs là các vị trí trong dialog trỏ lại ô.
Không coi refs là bằng chứng focus khi chưa đối chiếu. Hai lần Render có thể cùng khung hình.

Cần xác minh lớp popup, ô duy nhất, tín hiệu focus khi click thật/ngầm và chuỗi thay đổi
đồng bộ cả khi xóa trước khi cho nguồn này điều khiển nhập hoặc mua. Hiện cả F7 và Thử nhập SL
dừng trước xóa khi gặp focus XAJH/null. Với Edit chuẩn, kiểm hình học viền/nút trước click,
đọc trực tiếp bằng WM_GETTEXT và yêu cầu hai lần đọc mới đúng số sau nhập. Không OCR số.
