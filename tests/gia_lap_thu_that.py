"""Chạy thu_that.run() thật với app thật (F9 thật) trên một game giả, trong tiến trình riêng. Không đụng cửa sổ nào.

    python tests/gia_lap_thu_that.py <thư mục tạm> <tình huống>...      mỗi tình huống in ra một dòng JSON
Chạy riêng vì lệnh thay hàm bấm của cả module, nên không chạy chung với test khác; giữa hai tình huống thì trả lại như lúc nạp (restore).
"""
import contextlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import win32gui
from PIL import Image

import app as app_module
import app_logger
import game_target
import thu_that
from bag_config import BagFilterConfig
from config import AppConfig, StatRule, WeaponSkillFilter
from layout_source import ARTIFACT_CONFIRM, ARTIFACT_ITEM
from test_artifact_buttons import LOG, forge
from weapon_scan import WeaponReading, parse_weapon_skill

CLIENT = (*LOG.origin, *LOG.size)
OTHER_TITLE = "LouLx Game - VN - Kiếm Ảnh Tình Xưa - 66B  [ID:1050758]"


class Game:
    def __init__(self, case):
        self.case, self.clicks, self.guard, self.cover = case, [], None, False
        self.title, self.weapon, self.material = "LouLx Game - VN - Kiếm Ảnh Tình Xưa - Nhên", "Xích Ma Luyện Hồn", [30, 10]
        self.extra = ["Game_InviteTeam"] if case == "hộp có sẵn" else []
        self.scene = forge()
        if case == "thiếu ngay":
            self.material = [0, 10]
        self.frida_text = case not in ("không đọc được nguyên liệu", "chủ xác nhận", "chủ xác nhận thiếu", "chỉ OCR")
        self.ocr_text = case in ("chỉ OCR",)

    def click(self, _hwnd, x, y):
        self.clicks.append((x, y))
        case, n = self.case, len(self.clicks)
        if self.material:
            self.material[0] -= 10
        if case == "đổi nhân vật" and n == 1:
            self.title = OTHER_TITLE
        if case == "hộp lạ" and n == 1:
            self.extra.append("Game_BindConfirm")
        if case == "hộp thường" and n == 1:
            self.extra.append("Win_Popmsg")
        if case == "hết nguyên liệu" and n == 2:
            self.material[0] = 3
        if case == "đổi món" and n == 1:
            self.weapon = "Kiếm khác"
        if case == "phím dừng" and n == 1:
            self.guard.stop("phím F12")
        return "đã gửi"

    def opts(self):
        n = 0 if self.case == "không đổi" else len(self.clicks)
        n = 7 if self.case == "đổi OPT trước khi bấm" and self.guard.previewed else n
        good = self.case == "đạt sẵn" or self.case == "đạt sau 2" and n == 2
        return [f"Lực Đạo + {900 if good else 100 + n}", *(f"Sinh Lực + {i}" for i in range(6))]

    def snapshot(self):
        item = self.scene.material(self.scene.artifact, *self.material)
        if not self.frida_text:
            item["material"] = {"error": "không đọc được"}
        snap = self.scene.snapshot()
        snap.dialogs = [*({"name": name, "id": name, "kind": None, "layer": True, "hit": False, "image": False,
                           "pos": [0, 0], "size": [1, 1]} for name in self.extra), *snap.dialogs]
        return snap


class Reader:
    def __init__(self, game):
        self.game, self._layout = game, self

    def snapshot(self):
        return self.game.snapshot()

    def panels(self):
        return [SimpleNamespace(compare=False, dialog="Win_EquipServ_ArtifactRebuild", control="Img_Equip",
                                parts=((0, f"^ff9900{self.game.weapon}"), (11, "")))]

    def artifact_points(self, _hwnd, _wait):
        if self.game.case == "chưa mở bảng":
            return None
        snap = self.game.snapshot()
        return snap.frame(ARTIFACT_CONFIRM), snap.frame(ARTIFACT_ITEM)

    ensure = mark = detach = lambda self, *_a: None


def main(case, folder):
    folder.mkdir()
    game = Game(case)
    source = folder / "tool_chinh"
    source.mkdir()
    AppConfig(rules=[StatRule(name="Lực Đạo", min_value=500, required=True)], min_matched_rules=1, max_clicks=0,
              weapon_use_opts=True, weapon_skill_filter=WeaponSkillFilter(False, "", "", 1), beep_on_match=False,
              delay_after_click=0.05, delay_between_loops=0.02, target_window_title=OTHER_TITLE).save(source / "config.json")
    original = (source / "config.json").read_bytes()

    app_logger.LOGS_DIR = folder / "logs"
    win32gui.GetWindowText = lambda hwnd, real=win32gui.GetWindowText: game.title if hwnd == 1 else real(hwnd)
    game_target.window_pid = lambda _hwnd: 777
    game_target.GameTarget.resolve_hwnd = lambda self: 1 if self.pid == 777 else None
    wgc = SimpleNamespace(verify=lambda: None, geometry=SimpleNamespace(client=CLIENT),
                          grab=lambda bounds, _stop: Image.new("RGB", tuple(bounds[2:])))
    for name, value in {
            "is_tngh_game_window": lambda hwnd: hwnd == 1, "get_client_screen_rect": lambda _hwnd: CLIENT,
            "tooltip_scale": lambda _hwnd: 1.0, "describe_game_dpi": lambda *_a: "", "cursor_state": lambda _hwnd: None,
            "open_wgc_window": lambda *_a: contextlib.nullcontext(wgc), "weapon_background_click": game.click}.items():
        assert hasattr(app_module, name), name
        setattr(app_module, name, value)

    def scan(self, _cfg, _target, _stop, previous=None, *, wgc=None):
        image, lines = Image.new("RGB", (50, 50)), game.opts()
        same = previous is not None and previous.lines == lines
        return WeaponReading(image, image, lines, parse_weapon_skill("[Võ Đang]Trùng Kiếm+1"),
                             issue="[Frida] kết quả cũ." if same else "")

    reader, ui = Reader(game), app_module.AutoTayLuyenApp
    ui._weapon_frida_reader = lambda self: reader
    arm = thu_that.WeaponTrial.arm
    thu_that.Guard.previewed = False
    thu_that.WeaponTrial.arm = lambda self: (arm(self), setattr(game.guard, "previewed", True))
    ui._scan_weapon, ui._confirm_weapon_wgc = scan, lambda *_a: None
    app_module.VirtualHoverHook = lambda *_a, **_kw: Mock(point=lambda _h, p: (p, p))

    class Ocr:
        ensure_loaded = lambda self: None
        recognize_image = lambda self, *_a, **_kw: (["{}/{}".format(*game.material)] if game.ocr_text else [], None, 0)

    app_module.VietnameseOCREngine = Ocr
    thu_that.AFTER_CLICK_S, thu_that.PAUSE_S = 0.02, 0.0
    thu_that.listen_for_stop = lambda guard: setattr(game, "guard", guard) or (lambda: None)
    args = ["--thu", "vu-khi", "--pid", "778" if case == "sai PID" else "777", "--nhan-vat", "Nhên", "--cau-hinh", str(source)]
    if case != "xem trước":
        args += ["--mon", "[Võ Đang]Trùng Kiếm+1;" + ";".join(f"Sinh Lực +{i}" for i in range(6)) + (
            ";Lực Đạo + 900" if case == "đạt sẵn" else ";Lực Đạo + 99" if case == "khác món" else ";Lực Đạo+100")]
    if case.startswith("chủ xác nhận"):
        args += ["--nguyen-lieu", "15/10" if case.endswith("thiếu") else "229173/10"]
    if case == "sai nhân vật":
        game.title = OTHER_TITLE
    code = thu_that.run(app_module, thu_that.parse_args(args + ([] if case == "xem trước" else ["--bam-that"])))
    out = next((folder / "logs" / "ThuThat").iterdir())
    print("JSON" + json.dumps({
        "case": case,
        "code": code, "clicks": game.clicks, "result": (out / "ketqua.txt").read_text(encoding="utf-8"),
        "log": (out / "nhatky.txt").read_text(encoding="utf-8"), "files": sorted(p.name for p in out.iterdir()),
        "button": list(game.scene.snapshot().frame(ARTIFACT_CONFIRM).center),
        "untouched": (source / "config.json").read_bytes() == original and len(list(source.iterdir())) == 1}))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    patched = [app_module, app_module.AutoTayLuyenApp, AppConfig, BagFilterConfig, game_target, game_target.GameTarget, thu_that,
               thu_that.WeaponTrial, thu_that.Guard, win32gui, app_logger]
    clean = [dict(vars(owner)) for owner in patched]
    for number, name in enumerate(sys.argv[2:]):
        main(name, Path(sys.argv[1]) / str(number))
        for owner, before in zip(patched, clean):  # restore
            for key in set(vars(owner)) - set(before):
                delattr(owner, key)
            for key, value in before.items():
                if vars(owner)[key] is not value:
                    setattr(owner, key, value)
