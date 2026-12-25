"""Gói gửi cho máy khác: python exe/may_khac.py <TNGH-Tool-xxx.zip> <gói ra.zip>

Bỏ lệnh chạy thử thật (gắn với nhân vật của chủ), kèm cấu hình an toàn: tự mua tắt, chỉ quét thử bật, tự tìm nút bật.
"""
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = "TNGH-Tool/"
SAFE = {"auto_buy_enabled": False, "scan_only": True, "frida_text_mode": True, "frida_layout_mode": True,
        "no_mouse_mode": True, "auto_arrange_windows": False, "fast_destroy": True, "batch_filter": True, "destroy_order": "item_then_btn",
        "destroy_press_enter": True, "keep_move_mode": "click"}
HELP = """8. Goi nay danh cho may moi:
   - Giai nen ra mot thu muc MOI. Khong giai nen de len ban cu: goi co kem bag_config.json, de len se mat cau hinh Tui B cu.
   - Tui B mo san o che do: Chi quet thu BAT, Tu mua TAT, Khong chiem chuot BAT, Tu tim nut va o bang Frida BAT. Dong
     mau tren nut chay ghi ro F7 sap lam gi. Khi con ghi CHI QUET THU thi tool khong huy, khong mua, khong chuyen.
   - Khong can chon luoi tui, nut Sap xep, nut Huy, o so luong hay nut Mua: tool lay tu giao dien game, moi co man hinh.
   - Muon chay that: chon mot trong hai Tui De Vuong o muc 'Cat vao'; neu tu mua thi bam '+ Them mon' chon tung mon trong
     Shop J roi bam 'Nhan mon Shop J + De Vuong'; sau do moi bo tick Chi quet thu.
   - Huy nhanh theo tin hieu game dang BAT (nut tich o muc Toc do). Muon toc do cu thi bo tick. Thu that voi 5 mon truoc.
   - Loc loat (dang thu) dang BAT: doc OPT ca luoi tu bo nho game, cat mon dat truoc, roi huy loat mon khong dat. Loai mon
     gap lan dau va moi mon dat deu duoc re de so voi bang that, lech thi tu ve cach re tung mon. Bo tick la tat.
     Neu chep bag_config.json cu vao thi muc nay TAT, phai tick lai.
   - Vu Khi: mo bang Duc lai Than Khi co vu khi trong o thi khong can chon nut va diem re. Bang khac thi van phai chon tay.
   - Doi co cua so game sau khi chon tay thi tool bao chon lai, khong tu doan.
   - Lan dau tren may moi: mo Tui B, hai Tui De Vuong, Shop J, bang Duc lai Than Khi co vu khi trong o, dua chuot ra
     ngoai game roi bam 'Do may nay'. Doi man hinh, DPI hoac co cua so game thi do lai; quen do thi tool chi nhac.
   - Co loi: bam 'Do may nay' roi 'Tao file gui ve', gui file TNGH-GuiVe-....zip nam canh tool.
"""


def document(text: str) -> str:
    """DOC_TRUOC.txt không có mục 8, 9 (chạy thử thật) và không khuyên giải nén đè."""
    head, *_ = re.split(r"(?m)^8\. ", text)
    head, count = re.subn(r"(?ms)^4\. .*?(?=^5\. )", "4. Cap nhat ban moi: xem muc 8.\n", head)
    if count != 1 or "TNGH-Thu" in head:
        raise SystemExit("DOC_TRUOC.txt đã đổi, hãy xem lại exe/may_khac.py")
    return head + HELP


def make(source: Path, target: Path) -> None:
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as new:
        for info in old.infolist():
            if info.filename == ROOT + "TNGH-Thu.exe":
                continue
            data = old.read(info)
            if info.filename == ROOT + "DOC_TRUOC.txt":
                data = document(data.decode("utf-8")).replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")
            new.writestr(info, data)
        new.writestr(ROOT + "bag_config.json", json.dumps(SAFE, indent=2))


if __name__ == "__main__":
    make(Path(sys.argv[1]), Path(sys.argv[2]))
