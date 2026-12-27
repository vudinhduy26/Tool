# Thử tự tìm nút và ô (chỉ đọc)

Bản dò không click, không gõ phím, không mua, không hủy, không ghi bộ nhớ game.

1. Đóng tool auto. Trong game tự mở **Túi B**, **Shop J** và Túi Đế Vương (nếu dùng), bày như bình thường.
2. Nhấp đúp **ThuKhung32.bat**, gõ số của cửa sổ **TNGH_FREE** rồi Enter. Đừng kéo hộp trong vài giây đó.
3. Mở ảnh PNG vừa lưu trong **logs\ThuKhung32**:
   - Khung màu có số phải ôm đúng từng ô, nút HUY, XEP và các nút Mua 1..10 của Shop J.
   - Dấu cộng trắng là vị trí tool đang lưu. Gạch chéo hồng là chỗ đang bị hộp khác che.
4. Tự mở **hộp Mua** (chưa bấm Mua) rồi chạy lại một lần để kiểm nút MUA. Sau đó tự đóng hộp.
5. Chạy lại khi: rê chuột cho hiện tooltip, kéo Túi B đi chỗ khác, đổi cỡ cửa sổ, và full màn hình ở từng màn hình.

Gửi cả tệp PNG và JSONL cùng tên. Nếu chữ in ra có **✘**, gửi luôn, không cần thử lại.

## Khi báo thiếu vùng nhớ

Game 32-bit chỉ có 4 GB địa chỉ. Mỗi lần gắn rồi gỡ Frida giữ lại khoảng 4 MB tới khi đóng game, nên chơi lâu và gắn
nhiều lần thì Frida báo `unable to allocate target memory`. Bản dò thử lại tối đa 3 lần (sau 3, 6 và 10 giây). Vẫn lỗi
thì khởi động lại game; dò tiếp trên game đó chỉ tốn thêm bộ nhớ.

Log ghi từng bước, vùng nhớ trống trước khi gắn (`free_mb`: khoảng liền lớn nhất, tổng), nguyên văn lỗi và lý do mất
phiên. Dòng cuối chỉ ghi **Hook đã gỡ** khi phiên đã đóng thật.

F7 không thử gắn lại. F7 giữ một phiên Frida cho mỗi game tới khi đóng tool, và gỡ script sau mỗi lượt.

## Bật cho F7

Mặc định tắt. Chỉ bật khi ảnh dò đúng:

1. Trong **Nâng cao • Tốc độ, chuột và cách đọc**, bấm **Nhận món Shop J + Đế Vương** lúc Shop J và Túi Đế Vương đang mở.
   Kiểm lại danh sách rồi chọn Yes.
2. Tick **Tự tìm nút và ô bằng Frida (thử nghiệm)**.

Khi bật, tool không dùng vị trí đã lưu để bấm; mỗi cú bấm có một dòng `[Vị trí]` trong log. Trước mỗi lần bấm Mua, Hủy, Sắp xếp hoặc chuyển ô, tool kiểm lại hộp,
ô và vật che trong hai khung hình liên tiếp. Không khớp thì dừng. Bỏ tick là quay lại cách cũ.

Chưa tìm được bằng Frida nên không dùng chung với chế độ này: tự kéo hộp về chỗ cố định, nút xác nhận Hủy
(vẫn dùng Enter như cũ).

## Bằng chứng tĩnh

Đúng tệp TNGH_FREE (SHA-256 c6d8bec4…) và interfaces.pck. Bản game khác bị từ chối trước khi gắn Frida.

| Thứ cần tìm | Lớp hộp (RTTI) | Control |
| --- | --- | --- |
| Ô Túi B, 7 hàng × 5 cột | CDlgInventory 0xe9a774 | Item_00..Item_34, con trỏ tại +0x2d0 |
| Sắp xếp | CDlgInventory | Btn_Arrange, +0x370 |
| Hủy | CDlgInventory | Btn_Destroy, chỉ có tên, hộp không lưu con trỏ |
| Ô Túi Đế Vương, 4 × 5 | CDlgInventoryExtra 0xe9a9ac | Item_00..Item_19, +0x290, hộp Win_InventoryExtra1 (dưới) và 2 (trên) |
| Mua trong hộp Mua | CDlgQshopCheckSingle 0xe8752c | Btn_Buy, +0x2a4 |
| Ô SL trong hộp Mua | CDlgQshopCheckSingle | Edt_InputNum, +0x294 |
| Mua từng món Shop J | CDlgQshopSubItem 0xe86c7c | Btn_Buy1..Btn_Buy10, chỉ có tên |

Danh sách hộp được chụp trong AUIManager::Render (0xaa1cc0), theo đúng thứ tự trên dưới mà game dùng khi thử chuột.
Tọa độ = vùng vẽ + vị trí hộp + vị trí control, nhân DPI màn hình / DPI cửa sổ.

Tỷ lệ giao diện (0x47f3c0) = min(rộng/1024, cao/768). Trên 1 thì người chơi tự chỉnh từ 1 tới mức đó.
Cao 600 cho 0,78125. Full 1920×1200 ở 150% cho từ 1 tới 1,04. Full 1920×1080 ở 100% cho từ 1 tới 1,41.

Hộp Túi Đế Vương không cao 225 như XML: game (RVA 0x65d010) đặt lại chiều cao bằng đáy hàng ô cuối cộng lề 15, tức
int(216 × tỷ lệ) + int(15 × tỷ lệ): 179 ở 0,78125, 211 ở 0,918, 231 ở 1. Cỡ gốc suy ngược từ số đã bỏ phần lẻ (229, 230
hoặc 231) và giữ nguyên khi cửa sổ đổi cỡ, nên ở tỷ lệ 1 hộp có thể cao 229 hoặc 231. Vị trí 20 ô không đổi theo.
Danh sách món Shop J là hộp con, lấy cỡ từ control Sub_Item 501×354 của Shop J rồi suy ngược cỡ gốc, nên cỡ gốc
đổi 354 hoặc 355 theo tỷ lệ. Bản dò so đúng phép làm tròn đó.

## Đã xác minh trong game

23/12 14:26 (phóng to, tỷ lệ 0,949) và 14:29 (cửa sổ thường, 0,781): đủ 35 ô Túi B, Hủy, Sắp xếp, 20 ô mỗi Túi
Đế Vương và 10 nút Mua của Shop J, khớp mọi vị trí đã lưu.

23/12 15:11 (cửa sổ thường, hộp Mua đang mở): thêm nút Mua của hộp Mua, và báo đúng 4 nút Shop J bị hộp Mua che.
Cả ba bản chụp là dữ liệu kiểm thử.

## Chưa chứng minh được, cần bản dò trong game

- Tooltip có nằm ngoài danh sách hộp hay không.
- Chụp WGC và click ngầm khi full màn hình. Game có đường đổi độ phân giải màn hình; nếu vùng vẽ khác vùng cửa sổ
  thì cả bản dò lẫn F7 đều dừng.
- Tab đang mở của Túi B và trang đang mở của Shop J: chưa kiểm, giống cách chạy cũ.
- Hộp xác nhận sau khi bấm Hủy.
