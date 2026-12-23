# Thử SL 32 trên hộp Mua đã mở

1. Đóng tool auto. Tự mở hộp Mua Túi B, để rõ ô số lượng. **Không nhấn Enter, F7 hay Mua.**
2. Nhấp đúp **ThuSL32.bat**. Trong 8 giây đưa chuột vào giữa ô số lượng đúng cửa sổ game,
   giữ yên không click. Đừng để console che ô. Hộp xác nhận hiện bản game, PID và đầu SHA-256.
   Với bản LouLx đã thử, kiểm tra **TNGH_FREE** và **c6d8bec44f69**. Nếu bố cục giống ảnh cũ
   1581×900 ở 150%, tâm khung đen khoảng **(729, 459)** trong vùng game. Điểm (749, 458)
   của lượt 10:26 lệch phải khoảng 20 px so với tâm trong ảnh cũ. Không trỏ sát nút +/−.
   Chọn **Try Again** để trỏ lại trong 8 giây, **Continue** nếu đúng giữa ô, **Cancel** để dừng.
   Bản dò không tự đổi điểm theo ảnh cũ.
3. Giữ nguyên SL. Nếu sau khoảng 3 giây bản dò báo dừng, gửi log luôn, **không nhập lại**.
   Chỉ khi thấy **ĐÃ NHẬN Ô** mới tự click vào ô SL, xóa trống rồi nhập **10 → 100 → 1001 → 10**.
   Giữ mỗi số và mỗi lần trống khoảng 3 giây. Xóa hết trước khi nhập số tiếp theo.
   Không di chuyển cửa sổ, không mở ô khác. Nếu số tự đổi, ghi lại giá trị thực nhìn thấy.
4. Đợi 45 giây hoặc nhấn **Ctrl+C trong cửa sổ dò** để dừng sớm. Sau **ĐÃ DỪNG** mới tự bấm
   **Hủy** trong game. Gửi tệp mới nhất ở **logs\ThuSL32\SL32_*.jsonl** và thứ tự số nhìn thấy.
   **ĐÃ GHI LOG** kèm số mẫu 0 chỉ có nghĩa đã lưu chẩn đoán, chưa đọc được SL.

Mở bình thường trước. Nếu Windows báo chặn và game chạy với quyền Admin, có thể cần mở
launcher cùng mức quyền. Launcher không tự nâng quyền. Nếu vẫn bị chặn, dừng và gửi log.
Launcher dùng môi trường Python hiện có, không cài thêm, không đăng ký F7, không gửi phím hay click.
Không lưu ảnh, tên cửa sổ, văn bản tự do hay lỗi thô. Chỉ giữ tối đa hai mẫu mỗi đợt 250 ms,
tối đa 180 đợt. Agent có hẹn giờ tự tháo hook sau 47 giây nếu chương trình bị ngắt.

## Nguồn và giới hạn

Hai bản x86 có danh sách SHA-256 và RVA riêng trong probe_quantity.py. Trước khi gắn Frida,
launcher kiểm tra tệp xajh.exe của PID dưới chuột. Sau khi gắn, kiểm tra lại PID, tên tệp và
SHA-256 do Python tính từ đường dẫn Frida trả về. Agent kiểm tra slot 8 và chữ ký Render.

| Bản | AUIEditBox vtable | Render | Vị trí ô | So sánh UTF-16 | Đọc độ dài |
| --- | --- | --- | --- | --- | --- |
| TNGH | 0x10856dc | 0xbab100 | 0xb84b10 | 0xb85fc0 | 0xbafcf0 |
| TNGH_FREE | 0xedaed4 | 0xab3450 | 0xabbb30 | 0xabcf90 | 0xab80f0 |

Điểm con trỏ và gốc vùng game được Windows đổi riêng từ pixel màn hình sang đơn vị của
cửa sổ game rồi trừ nhau. Ví dụ ở 144/96 DPI, (726, 460) px trong client tương ứng khoảng
(484, 307) trong game. Bản dò giữ nguyên điểm màn hình (screen), gốc vùng game (origin),
physical, game, size, monitor_dpi, window_dpi và awareness. Không đổi ngược điểm client ra
màn hình vì thao tác này có thể làm mất 1 px ở tỷ lệ 150%. Khi kiểm tra lại cùng điểm,
after_yes ghi changed rỗng nếu mọi trường khớp, hoặc từng cặp trước/sau khi khác.
Bản dò dừng khi có thay đổi, kể cả khi gốc cửa sổ dịch một pixel.
Bộ đếm tích lũy calls → editHits → pointHits → dialogHits lần lượt cho biết số lần gọi
Render, đúng loại AUIEditBox, trùng vùng giữa ô và đúng lớp hộp thoại được phép.
Nếu không có điểm khớp sau 12 đợt, nearest ghi một độ lệch gần nhất cho mỗi giả thuyết
trong giới hạn ±48 ngang, ±24 dọc. sumGame là điểm game trừ tâm ước tính theo gốc dialog
cộng vị trí ô, localGame bỏ gốc dialog, sumPixels so sánh theo pixel client. Các cặp này
có thể thuộc các đối tượng khác nhau và không chứng minh đã thấy ô SL. Không ghi chữ
hay địa chỉ của các ô trượt. Chỉ sumGame được dùng để xét đúng tâm như trước.
Chỉ đọc chữ sau khi nhận diện duy nhất qua hai đợt. Chỉ mời nhập khi hai đợt tiếp theo
có cùng giá trị từ cùng đối tượng, số thứ tự mẫu tăng. Đây là bước dò, chưa xác nhận focus.

Cả hai bản cộng vị trí dialog vào tọa độ ô. Hàm so sánh dùng chuỗi tại +0xb8 và
độ dài tại con trỏ chuỗi trừ 8. Đây là ứng viên, chưa biết có cập nhật theo mỗi lần gõ.

Chỉ đọc ứng viên ở tâm ô được chủ xác nhận, giới hạn lớp dialog số/cửa hàng bằng RVA của
vtable theo RTTI bản game này. Lớp lạ chỉ tăng rejected và ghi dialogRva để đối chiếu,
không đọc nội dung. Dừng nếu gặp đối tượng khác tại cùng điểm. Chỉ xuất trống, 1, 10, 100, 1001.
calls/errors là bộ đếm tích lũy. samples rỗng nghĩa là thiếu mẫu. Chỉ text="" có độ dài 0
và ký tự kết thúc mới là ứng viên trống. key là cặp địa chỉ dialog/ô, type là lớp dialog,
refs là các vị trí trong dialog trỏ lại ô. Hai lần Render có thể cùng khung hình.
Cần đối chiếu lớp popup và tín hiệu focus với game thật trước khi bật nguồn tự vẽ cho luồng mua.
