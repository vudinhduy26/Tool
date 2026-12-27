# Bản thử chỉ đọc: bộ đếm "Dùng X/130" bằng Frida

Bản này **chỉ đọc**. Nó không rê chuột, không bấm, không gõ phím, không sửa game và không mua hay hủy gì. Nó gắn Frida vào game rồi ghi mọi số dạng `X/Y` mà giao diện game vẽ (Túi B, Túi Đế Vương...), kèm giờ và nguồn (địa chỉ chỗ gọi trong `xajh.exe`).

## Chuẩn bị
- Mở game và đăng nhập. Mở Túi B để thấy dòng "Dùng: X/130".
- **Không** chạy F7 của tool chính trong lúc thử. Tool chính có thể vẫn mở, chỉ cần không chạy Auto.
- Chạy `DemTuiB_Thu.bat`. Bấm *Yes* khi Windows hỏi quyền Admin.
  - Nếu đang mở nhiều game, bản thử sẽ hỏi PID.
  - Nếu báo `unable to allocate target memory`, chạy lại lần nữa (thường lần hai thì được), hoặc khởi động lại game.

## Đánh mốc thời điểm thao tác
- Bấm vào cửa sổ bản thử, gõ ghi chú ngắn (ví dụ `bam huy`, `dong tui`, `mo tui`, `sap xep`) rồi Enter **ngay lúc** làm thao tác đó trong game. Enter trống cũng được.
- Mỗi mốc được ghi vào log (`"event": "moc"`) với giờ lấy ngay lúc Enter, kèm số của mọi nguồn lúc đó. Từ đó tính được độ trễ tới dòng `ĐỔI ...`.
- Dòng đầu log (`"event": "bat_dau"`) ghi PID, đường dẫn exe và cửa sổ game đang đọc.

## Các bước (không tiêu vật phẩm)
Mỗi bước nên chờ khoảng 5 s, rồi ghi lại số trên game và giờ để đối chiếu với cửa sổ bản thử.

1. **Túi B mở:** cửa sổ phải có một nguồn `★ ứng viên Túi B` với đúng số "Dùng" trên game, ví dụ `xajh.exe+0x98c55: 13/130 | đang vẽ`.
2. **Đóng Túi B:** nguồn đó phải chuyển sang `NGỪNG vẽ`. Mở lại thì phải chuyển sang `VẼ LẠI`, vẫn đúng số.
3. **Mở/đóng Túi Đế Vương:** phải thấy một nguồn **khác** (ví dụ `0/100`), không lẫn với Túi B.
4. **Kéo 1 món từ Túi B sang Túi Đế Vương:** số Túi B giảm 1, số Đế Vương tăng 1. Kéo trả lại thì số Túi B tăng 1. Không mất món nào.
5. **Bấm Sắp xếp Túi B:** số Túi B không đổi.
6. **Mở Thương Thành và gõ số lượng (ví dụ 100), nhưng KHÔNG bấm Mua:** xem có nguồn mới nào xuất hiện hay số Túi B có đổi không. Đúng ra là không đổi.
7. **Thu nhỏ game, hoặc để game chạy nền rồi bấm sang cửa sổ khác:** xem nguồn Túi B còn `đang vẽ` hay `NGỪNG vẽ`, và số lần `_vswprintf .../s` trong bảng tóm tắt.
8. **(Tùy chọn, có tiêu 1 món rác)** Hủy tay 1 món rác:
   - đánh mốc `bam huy` đúng lúc bấm xác nhận Hủy;
   - đánh mốc `mat` khi món biến mất trên màn hình;
   - xem giờ cửa sổ bản thử báo `ĐỔI ... 13/130 → 12/130`;
   - ghi lại món đó ở ô nào, trước và sau khi biến mất;
   - nếu muốn, bấm Sắp xếp NGAY sau khi bấm Hủy (khi món chưa biến mất), đánh mốc `sap xep` và chụp ảnh xem món đang chờ xóa nằm ở ô nào.

Bấm Ctrl+C (hoặc đóng cửa sổ) để dừng. Frida tự gỡ khỏi game khi dừng.

## Gửi lại
Gửi file `logs\dem_tui_b_<giờ>.jsonl`, ảnh chụp dòng "Dùng" của game ở từng bước, và giờ thực hiện từng bước.

## Trong F7 (tool chính, sau khi PR được merge)
- **Kiểm chứng trước khi tin:** lúc bắt đầu, F7 tự dò nguồn `%d/%d`. Nó chỉ tin bộ đếm khi đúng **một** nguồn chỉ vẽ đúng số của dòng "Dùng X/130" đọc thẳng từ game (chữ game đang vẽ khớp số ô có đồ trong bộ nhớ túi), trước và sau lúc dò. Khi đó log ghi `Bộ đếm Frida: đã kiểm chứng nguồn Túi B ...`.
- **Không tin được thì không dùng bộ đếm:** khi không khớp hoặc nhiều nguồn cùng số, log ghi `chưa kiểm chứng ...; đọc thẳng từ game` và F7 dùng số đọc thẳng. Không đọc thẳng được thì F7 dừng, không hủy, không mua.
- **Mất số giữa chừng thì dừng:** sau khi đã tin bộ đếm, nếu số ngừng được vẽ (túi đóng, game thu nhỏ, sai PID), F7 dừng an toàn, không dùng số cũ, không mua và không hủy.
- **Tắt bộ đếm:** đặt `"frida_usage_counter": false` trong `bag_config.json`.
