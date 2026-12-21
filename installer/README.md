# TNGH Offline cho Windows x64

Dùng Windows 10 từ 2004 (build 19041) hoặc Windows 11 x64. Chạy Setup.exe bằng tài khoản sẽ dùng phần mềm rồi mở TNGH Offline từ Desktop hoặc Start Menu. Không cần Python hoặc tải model lần đầu. Bản này chưa ký số. So sánh SHA256 với người gửi trước khi chạy.

Bản Offline không có Frida, rê ảo, ghi dấu chuột và các thao tác Túi B yêu cầu Frida. Thanh thông báo trên cửa sổ giải thích giới hạn. Người dùng tự chọn chế độ chuột. Ba tab giữ nguyên từ UI. Chọn lại cửa sổ, vùng, điểm và tự tạo ảnh mẫu trên máy đích. Không mang theo ảnh trò chơi hoặc cấu hình từ máy build.

Thoát ứng dụng trước khi cài đè. Cấu hình, ảnh mẫu và log nằm ở %LOCALAPPDATA%\TNGHOfflineData, tách khỏi thư mục cài. Gỡ bằng Settings > Apps. Dữ liệu riêng vẫn được giữ.

## Build

Dùng checkout sạch, CPython 3.12 x64 có Tcl/Tk, Visual Studio 2022 Build Tools với VC143 x64 CRT có quyền phân phối và Inno Setup 7.1.1. Truyền đường dẫn ISCC.exe và thư mục Microsoft.VC143.CRT nếu khác mặc định. Chạy PowerShell ở gốc repo.

    python -m venv .build
    .build\Scripts\python -m pip install -r installer\requirements.lock
    .build\Scripts\python -I installer\build.py
    .\installer\package.ps1 -Compiler 'C:\Tools\Inno Setup 7\ISCC.exe'

Chỉ chạy bước sau nếu bước trước thành công. Kết quả là .build\Setup.exe. Môi trường build cần mạng cho wheel và hai model RapidOCR có kiểm SHA256. Có thể đặt trước các model đúng hash vào .build\Lib\site-packages\rapidocr\models. Không thêm dữ liệu cá nhân vào môi trường. Dùng môi trường mới mỗi lần nâng UI và rà lại danh sách module trong build.py, tên tài nguyên và các chỗ xác định thư mục dữ liệu. Giữ AppId, cập nhật AppVersion.

PyInstaller thu thập Python, Tcl/Tk, pywin32, pynput, WinRT/WGC, MSS, OpenCV, NumPy, Pillow, ONNX Runtime và RapidOCR. Dùng PP-OCRv4 detection và Latin PP-OCRv5 recognition. Bản dựng thay module rê ảo bằng giao diện báo thiếu tính năng trong thư mục staging. Các tệp giấy phép từ wheel và Python nằm dưới _internal\licenses. Kiểm tra điều khoản của công cụ, runtime và model trước khi phân phối ngoài phạm vi cá nhân.

## Kiểm thử

Trên tài khoản thử, cài và mở shortcut với tham số --self-test. Lệnh này mở ba tab, bỏ qua phím nóng, kiểm tra import WGC, đọc danh mục kỹ năng, lưu cấu hình thử và nhận dạng ảnh chữ tạo tại chỗ với socket Python bị chặn. Xem %LOCALAPPDATA%\TNGHOfflineTest\test.txt, dòng cuối phải là PASS. Không dùng kết quả để suy ra khả năng chụp WGC thực tế hoặc điều khiển game. Kiểm tra cả cài đè và gỡ, shortcut phải biến mất sau gỡ.
