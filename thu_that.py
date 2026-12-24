"""Chạy thử THẬT có giới hạn trên một nhân vật, bằng đúng vòng chạy của tool. Mặc định chỉ xem trước, không bấm.

    TNGH-Thu.exe --thu vu-khi --pid <PID> --nhan-vat Nhên --cau-hinh <thư mục tool chính> --mon '<OPT và kỹ năng>' [--bam-that]

Số nguyên liệu lấy từ chữ trong game qua Frida, không được thì OCR. Cả hai không chắc thì không bấm, trừ khi chủ ghi số đã
nhìn bằng mắt: --nguyen-lieu 229173/10. Tham số này chỉ có ở lệnh thử này và luôn được in ra log khi được dùng.
--mon là món chủ cho phép đúc, đúng như bước xem trước in ra; OPT trong game khác thì không bấm lần nào.
Có --bam-that thì xem trước, chờ 5 giây rồi bấm, trong cùng một phiên Frida; xem trước không đạt điều kiện thì không bấm.
Vũ Khí: bấm F9 của tool, chỉ nút Đúc lại của bảng Đúc lại Thần Khí, tối đa 3 lần, không mua/hủy/chuyển món nào.
Túi B: xem thu_tui_b.py. Mua một lượt 5 món, chỉ hủy hoặc chuyển đúng 5 món đó. --tiep-tuc <thư mục kết quả của lượt đã
mua>: không mua, chỉ xử lý nốt đúng các món lượt đó đã đọc mà chưa hủy/chuyển.
Cấu hình được chép từ thư mục tool chính sang thư mục kết quả rồi đọc bản chép; bản gốc không bao giờ bị ghi.
Dừng: Ctrl+C, F12, F8, F10 hoặc Esc. Lệnh không tự nâng quyền.
Kết quả: logs/ThuThat/<giờ chạy>_<phần>/ketqua.txt, nhatky.txt, mon.jsonl và ảnh cửa sổ game trước, sau mỗi lần bấm.
"""
from __future__ import annotations

import argparse
import datetime
import re
import shutil
import threading
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from kiem_tra_doc import Report, close_hooks, open_app
from layout_source import held_title
from thu_tui_b import BagTrial

FLAG = "--thu"
# Chủ chốt 23/12/2026: mỗi phần chỉ được chạy trên đúng nhân vật này.
CHARACTERS = {"vu-khi": "Nhên", "tui-b": "66B"}
WEAPON_CLICKS = 3
PAUSE_S = 5.0  # Giữa xem trước và bấm thật, để kịp đọc và bấm F12.
AFTER_CLICK_S = 0.35
# Hộp tự hiện mà không hỏi gì (log dò 23/12 22:36): bảng món, tin nhắn, thông báo nổi.
QUIET_DIALOGS = {"Win_HintBoard", "Win_HintCompare", "Win_ChatFetion", "Win_Popmsg"}
STOP_KEYS = ("f12", "f10", "f8", "esc")


class Refused(ValueError):
    """Không đủ điều kiện để bấm. Chưa bấm gì thêm."""


def character_of(title: str) -> str:
    """'LouLx Game - VN - Kiếm Ảnh Tình Xưa - 66B  [ID:1050758]' -> '66B'. Tiêu đề không có tên thì rỗng."""
    parts = re.sub(r"\s*\[ID:\d+\]\s*$", "", unicodedata.normalize("NFC", title or "")).split(" - ")
    return parts[-1].strip() if len(parts) >= 3 else ""


def item_text(reading) -> str:
    """'OPT 1; OPT 2; [Phái]Kỹ năng+1' để in ra và nhận lại qua --mon."""
    skill = reading.skill
    return "; ".join([*reading.lines, *([f"[{skill.sect}]{skill.name}+{skill.level}"] if skill else [])])


def item_parts(text: str) -> list[str]:
    """Các OPT của một món để so hai món: chỉ bỏ qua khoảng trắng, thứ tự và cách mã hóa dấu."""
    return sorted(filter(None, ("".join(unicodedata.normalize("NFC", part).split()) for part in text.split(";"))))


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="TNGH-Thu.exe", description="Chạy thử thật có giới hạn. Mặc định chỉ xem trước.")
    parser.add_argument(FLAG, dest="part", choices=sorted(CHARACTERS), required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--nhan-vat", dest="name", required=True)
    parser.add_argument("--cau-hinh", dest="config", type=Path, required=True)
    parser.add_argument("--mon", dest="item", default="", help="món được phép đúc: 'OPT 1; OPT 2; [Phái]Kỹ năng+1'")
    parser.add_argument("--nguyen-lieu", dest="material", default="",
                        help="'đang có/cần' chủ nhìn thấy trên bảng, chỉ dùng khi Frida và OCR đều không đọc được")
    parser.add_argument("--tiep-tuc", dest="resume", type=Path,
                        help="tui-b: thư mục kết quả của lượt đã mua; xử lý nốt đúng các món đó, KHÔNG mua thêm")
    parser.add_argument("--bam-that", dest="real", action="store_true")
    args = parser.parse_args(argv)
    args.name = unicodedata.normalize("NFC", args.name).strip()
    if args.name != CHARACTERS[args.part]:
        parser.error(f"phần {args.part} chỉ được chạy trên nhân vật {CHARACTERS[args.part]}, không phải {args.name!r}")
    if args.part == "vu-khi" and args.real and not item_parts(args.item):
        parser.error("bấm thật cần --mon '...' đúng như bước xem trước in ra")
    if args.material:
        match = re.fullmatch(r"([0-9]{1,9})/([0-9]{1,6})", args.material.replace(" ", ""))
        if args.part != "vu-khi" or not match or int(match[2]) <= 0:
            parser.error("--nguyen-lieu chỉ dùng cho vu-khi, dạng <đang có>/<cần>, ví dụ 229173/10")
        args.material = int(match[1]), int(match[2])
    if args.resume and args.part != "tui-b":
        parser.error("--tiep-tuc chỉ dùng cho tui-b")
    if args.pid <= 0:
        parser.error("PID không hợp lệ")
    return args


def copy_config(source: Path, folder: Path, name: str) -> Path:
    """Chép cấu hình của chủ vào thư mục kết quả. Chỉ đọc bản gốc."""
    original, copy = Path(source) / name, folder / f"cau_hinh_{name}"
    if not original.is_file():
        raise Refused(f"Không thấy {original}.")
    shutil.copyfile(original, copy)
    return copy


class Printed(Report):
    def note(self, text: str) -> None:
        super().note(text)
        print(text, flush=True)


class Guard:
    """Điều kiện phải đúng ngay trước mỗi lần bấm: chưa bị dừng, đúng PID, đúng nhân vật, không có hộp lạ."""

    def __init__(self, pid: int, name: str, report: Report, *, title_of=None, pid_of=None):
        import win32gui
        from game_target import window_pid
        self.pid, self.name, self.report = pid, name, report
        self._title_of, self._pid_of = title_of or win32gui.GetWindowText, pid_of or window_pid
        self.stopped, self.reason = threading.Event(), ""
        self.on_stop = lambda reason: None
        self.known: set[str] | None = None

    def stop(self, reason: str) -> None:
        if not self.stopped.is_set():
            self.reason = reason
            self.stopped.set()
            self.report.note(f"DỪNG: {reason}")
            self.on_stop(reason)

    def check(self, hwnd: int) -> None:
        if self.stopped.is_set():
            raise Refused(f"Đã dừng: {self.reason}")
        if self._pid_of(hwnd) != self.pid:
            raise Refused(f"Cửa sổ game không còn thuộc PID {self.pid}.")
        title = self._title_of(hwnd)
        if character_of(title) != self.name:
            raise Refused(f"Nhân vật trên cửa sổ là {character_of(title) or 'không rõ'!r} (tiêu đề {title!r}), "
                          f"không phải {self.name!r}.")

    def dialogs(self, snapshot, expected=(), holding=None) -> None:
        """Lần đầu ghi các hộp đang mở; sau đó hộp nào mới hiện mà không nằm trong `expected` thì từ chối.

        holding: ô mà bước này vừa nhấc món lên. Chuột cầm món của ô khác, hay cầm món lúc không nhấc, đều từ chối.
        """
        held = snapshot.held()
        if held is not None and held != holding:
            raise Refused(f"Chuột đang dính món của {held_title(held)}"
                          + (f", không phải {held_title(holding)}." if holding else " ngoài lúc chuyển hoặc hủy món. "
                             "Hãy bấm trái vào đúng ô đó để đặt món về chỗ cũ."))
        names = {d["name"] or d["id"] for d in snapshot.dialogs if d["layer"] and d["kind"] != "drag"}
        boxes = sorted(n for n in names if n.startswith(("Game_", "Win_Message")) and n not in expected)
        if boxes:
            raise Refused(f"Game đang hiện hộp hỏi {', '.join(boxes)}.")
        if self.known is None:
            self.known = names
        elif strange := sorted(names - self.known - QUIET_DIALOGS - set(expected)):
            raise Refused(f"Game vừa hiện hộp lạ {', '.join(strange)}.")


def describe_weapon_filter(cfg) -> str:
    def one(rule):
        value = f" từ {rule.min_value:g}" if rule.min_value is not None else ""
        return f"{rule.name}{value}{' (bắt buộc)' if rule.required else ''}"
    rules = [r for r in cfg.rules if r.enabled and r.name.strip()]
    skill = cfg.weapon_skill_filter
    return " VÀ ".join([
        *([f"ít nhất {min(cfg.min_matched_rules, len(rules))}/{len(rules)} OPT trong: {'; '.join(map(one, rules))}"]
          if cfg.weapon_use_opts else []),
        *([f"kỹ năng [{skill.sect}]{skill.name} từ +{skill.min_level}"] if skill.enabled else [])]) or "không có điều kiện"


def plain(text: str) -> str:
    return " ".join(re.sub(r"\^[0-9A-Fa-f]{6}", "", text).split())


class WeaponTrial:
    """Gắn giới hạn vào vòng F9 thật: app.start_auto() và app._auto_loop chạy nguyên, chỉ các bước quanh cú bấm bị bọc."""

    CONFIG = "config.json"
    TITLE = "Vũ Khí"
    TOTAL_S, HARD_S = 60.0, 75.0
    ALLOW = ("weapon_background_click", "_post_left_click")

    def __init__(self, app_module, app, guard: Guard, report: Report, item: str = "", seen=None):
        self.item, self.seen = item, seen or None  # seen: (đang có, cần) chủ xác nhận bằng mắt.
        self.module, self.app, self.guard, self.report = app_module, app, guard, report
        self.clicks, self.wgc, self.name = 0, None, None
        self.readings: list[dict] = []
        self.armed, self.reason = False, ""

    def configure(self, path: Path):
        """Bộ lọc và vị trí của chủ; chỉ siết thêm số lần bấm và kiểu chạy nền."""
        cfg = type(self.app.config).load(path)
        cfg.max_clicks = min(cfg.max_clicks or WEAPON_CLICKS, WEAPON_CLICKS)
        cfg.weapon_hover_mode, cfg.weapon_capture_mode, cfg.click_mode = "virtual", "wgc", "background"
        cfg.save_match_screenshot = False
        self.app.config = cfg
        self.app._load_config_to_ui()
        return cfg

    def work(self, hwnd: int, real: bool, pause) -> bool:
        """Trả True: xem trước đạt mọi điều kiện, luồng chính bấm F9."""
        self.preview(self.app.config, hwnd)
        if real:
            pause()
            self.arm()
        return real

    # ---- đọc game ----

    def layout(self):
        reader = self.app._weapon_frida_reader()._layout
        if reader is None:
            raise Refused("Không hỏi được khung bảng của game (xem nhatky.txt).")
        return reader

    def weapon_name(self) -> str:
        """Tên món trên bảng game đang vẽ, chỉ khi đang rê đúng ô vũ khí của bảng Đúc lại Thần Khí."""
        panel = next((p for p in self.layout().panels() if not p.compare), None)
        if panel is None or (panel.dialog, panel.control) != ("Win_EquipServ_ArtifactRebuild", "Img_Equip"):
            raise Refused("Bảng món game đang vẽ không phải của ô vũ khí trong bảng Đúc lại Thần Khí.")
        name = plain(next((text for index, text in panel.parts if index == 0), ""))
        if not name:
            raise Refused("Không đọc được tên vũ khí.")
        return name

    def picture(self, client):
        return self.wgc.grab(tuple(client), self.guard.stopped)

    def material(self, image, client) -> tuple[int, int] | None:
        """(đang có, cần) của nguyên liệu: chữ trong game, rồi OCR, rồi số chủ xác nhận. None nếu không có nguồn nào."""
        from layout_source import StopProbe, artifact_material
        note, snap = self.report.note, self.layout().snapshot()
        try:
            found = artifact_material(snap)
            note(f"Nguyên liệu đọc từ chữ trong game (Frida): {found[0]}/{found[1]}.")
            return found
        except StopProbe as exc:
            note(f"Frida không đọc được số nguyên liệu: {exc} Thử OCR.")
        found = self.material_ocr(image, client, snap)
        if found:
            note(f"Nguyên liệu đọc bằng OCR: {found[0]}/{found[1]}.")
        elif self.seen:
            have, need = self.seen
            found = have - self.clicks * need, need
            note(f"DÙNG SỐ NGUYÊN LIỆU CHỦ XÁC NHẬN BẰNG MẮT: --nguyen-lieu {have}/{need}, đã bấm {self.clicks} lần, "
                 f"còn tính là {found[0]}. Frida và OCR đều không đọc được.")
        return found

    def material_ocr(self, image, client, snap) -> tuple[int, int] | None:
        """Ít nhất hai lần đọc rõ 'số/số' và mọi lần đọc rõ đều ra cùng một số."""
        dialog = snap.dialog("artifact")
        item = next((c for c in dialog["controls"] if c["name"] == "Img_Item" and c["shown"]), None)
        if item is None:
            return None
        frame = snap.control_frame(dialog, item)
        # Số dài như 229233/10 tràn ra ngoài biểu tượng: cắt sát biểu tượng sẽ đọc thiếu chữ số.
        # Biểu tượng cuộn nằm sau chữ làm một cách cắt đọc hỏng (24/12: 229173/10 thành 22917.3/10), nên cắt hai kiểu.
        x, y, w, h = frame.left - client[0], frame.top - client[1], frame.width, frame.height
        found = []
        for left, top, right, bottom in ((-0.85, 0.17, 2.3, 0.93), (-0.2, 0, 2.35, 0.93)):
            crop = image.crop((round(x + left * w), round(y + top * h), round(x + right * w), round(y + bottom * h)))
            for upscale, invert in ((2.5, True), (4, False)):
                text = "".join(self.app.ocr.recognize_image(crop, upscale=upscale, invert=invert)[0] or [])
                if match := re.fullmatch(r"([0-9]+)/([0-9]+)", text.replace(" ", "")):
                    found.append((int(match[1]), int(match[2])))
        return found[0] if len(found) >= 2 and len(set(found)) == 1 else None

    def _item_problem(self, reading) -> str:
        if self.item and item_parts(item_text(reading)) != item_parts(self.item):
            return f"Món trong ô là {item_text(reading)!r}, khác món được phép đúc {self.item!r}."
        return ""

    def _material_problem(self, material) -> str:
        if material is None:
            return "Không đọc chắc được số nguyên liệu trên bảng."
        if material[0] < material[1]:
            return f"Thiếu nguyên liệu: có {material[0]}, cần {material[1]}."
        return ""

    # ---- xem trước ----

    def preview(self, cfg, hwnd: int) -> None:
        """Đọc một lần như F9 rồi in ra sẽ bấm gì. Ném Refused nếu chưa đủ điều kiện bấm."""
        app, note = self.app, self.report.note
        self.guard.check(hwnd)
        app._virtual_hover.attach(hwnd)
        try:
            app._weapon_frida_reader().ensure(hwnd)
            target = app._weapon_scan_target(cfg, hwnd)
            button, client = app._weapon_game_click, target[1]
            if not button:
                raise Refused("Bảng Đúc lại Thần Khí chưa mở.")
            self.guard.dialogs(self.layout().snapshot())
            with app._weapon_capture_session(cfg, target) as self.wgc:
                wgc = self.wgc
                reading = app._scan_weapon(cfg, target, self.guard.stopped, None, wgc=wgc)
                if reading is None:
                    raise Refused("Đã dừng khi đang đọc.")
                if reading.issue:
                    raise Refused(reading.issue)
                name = self.weapon_name()
                image = self.picture(client)
                self.report.image("xem_truoc", image)
                material = self.material(image, client)
            ev = app._evaluate_weapon(cfg, reading)
            skill = reading.skill
            note(f"Nhân vật: {self.guard.name}, PID {self.guard.pid}")
            note(f"Vũ khí trong ô: {name}")
            note(f"OPT hiện tại: {'; '.join(reading.lines)}; kỹ năng [{skill.sect}]{skill.name}+{skill.level}")
            note(f"Tham số cho món này: --mon '{item_text(reading)}'")
            note(f"Bộ lọc: {describe_weapon_filter(cfg)}")
            note(f"Kết luận: {'ĐANG ĐẠT bộ lọc, sẽ không bấm' if ev.is_match else 'chưa đạt'} ({ev.issue or ev.summary})")
            note(f"Nguyên liệu: {f'có {material[0]}, mỗi lần cần {material[1]}' if material else 'không đọc được'}")
            note(f"Sẽ bấm: nút Đúc lại của bảng Đúc lại Thần Khí ở {button} px, tối đa {cfg.max_clicks} lần, dừng ngay khi đạt. "
                 "Không mua, không hủy, không chuyển món.")
            self.report.row(step="xem trước", weapon=name, opts=reading.lines, match=ev.is_match, material=material,
                            skill=f"[{skill.sect}]{skill.name}+{skill.level}", button=button)
            self.name = name
            if problem := self._item_problem(reading):
                raise Refused(problem)
            if self.item:
                note("Đúng món được phép đúc.")
            if ev.issue:
                raise Refused(ev.issue)
            if not ev.is_match and (problem := self._material_problem(material)):
                raise Refused(problem)
        finally:
            self.wgc = None
            app._weapon_frida_reader().detach("Xong bước xem trước.")
            app._virtual_hover.detach("Xong bước xem trước.")

    # ---- bấm thật ----

    def arm(self) -> None:
        """Bọc các bước của F9. Gọi đúng một lần, sau khi xem trước không bị từ chối."""
        app, module = self.app, self.module
        session, confirm, evaluate = app._weapon_capture_session, app._confirm_weapon_wgc, app._evaluate_weapon
        click, stop_auto = module.weapon_background_click, app.stop_auto

        @contextmanager
        def keep_wgc(config, target):
            with session(config, target) as wgc:
                self.wgc = wgc
                try:
                    yield wgc
                finally:
                    self.wgc = None

        def checked(config, target, reading, wgc, stop):
            confirm(config, target, reading, wgc, stop)  # Bảng OPT còn y nguyên như lúc đọc.
            if not self.clicks and (problem := self._item_problem(reading)):
                raise Refused(problem)
            hwnd, client = target[:2]
            self.guard.check(hwnd)
            name = self.weapon_name()
            if name != self.name:
                raise Refused(f"Món trong ô đổi từ {self.name!r} sang {name!r}.")
            image = self.picture(client)
            self.report.image(f"lan_{self.clicks + 1}_truoc", image)
            material = self.material(image, client)
            self.report.note(f"Trước lần bấm {self.clicks + 1}: nguyên liệu {material and f'{material[0]}/{material[1]}'}.")
            if problem := self._material_problem(material):
                raise Refused(problem)

        def limited(hwnd, x, y):
            if self.clicks >= WEAPON_CLICKS:
                raise Refused(f"Đã đủ {WEAPON_CLICKS} lần bấm.")
            from layout_source import ARTIFACT_CONFIRM
            snap = self.layout().snapshot()
            if (x, y) != app._weapon_game_click or not snap.frame(ARTIFACT_CONFIRM).contains((x, y)):
                raise Refused(f"Điểm ({x}, {y}) không phải nút Đúc lại của bảng Đúc lại Thần Khí.")
            if by := snap.cover(ARTIFACT_CONFIRM):
                raise Refused(f"Nút Đúc lại đang bị {by} che.")
            self.guard.dialogs(snap)
            self.guard.check(hwnd)  # Sau cùng, sát cú bấm nhất.
            self.clicks += 1  # Đếm trước: gửi lỗi giữa chừng vẫn tính là một lần.
            message = click(hwnd, x, y)
            self.report.note(f"ĐÃ BẤM lần {self.clicks}/{WEAPON_CLICKS} nút Đúc lại ở ({x}, {y}) px.")
            self.report.row(step="bấm", click=self.clicks, point=(x, y), time=datetime.datetime.now().isoformat())
            self.guard.stopped.wait(AFTER_CLICK_S)
            self._after_click()
            return message

        def recorded(config, reading):
            ev = evaluate(config, reading)
            skill = reading.skill and f"[{reading.skill.sect}]{reading.skill.name}+{reading.skill.level}"
            row = {"after_click": self.clicks, "opts": list(reading.lines), "skill": skill, "match": ev.is_match,
                   "issue": ev.issue}
            self.readings.append(row)
            self.report.row(step="đọc", **row)
            self.report.image(f"bang_sau_lan_{self.clicks}", reading.raw)
            return ev

        def stopped(reason="Đã dừng.", *args, **kwargs):
            self.reason = reason
            stop_auto(reason, *args, **kwargs)

        self.armed = True
        app._weapon_capture_session, app._confirm_weapon_wgc = keep_wgc, checked
        app._evaluate_weapon, app.stop_auto = recorded, stopped
        module.weapon_background_click = limited

    def _after_click(self) -> None:
        """Ảnh sau khi bấm, kể cả khi đã bị dừng; rồi xem game có hỏi gì không."""
        try:
            image = self.wgc.grab(tuple(self.wgc.geometry.client), threading.Event())
            self.report.image(f"lan_{self.clicks}_sau", image)
        except Exception as exc:
            self.report.note(f"Không chụp được ảnh sau lần bấm {self.clicks}: {exc}")
        self.guard.dialogs(self.layout().snapshot())

    def summary(self) -> tuple[str, str]:
        lines = [f"đã bấm {self.clicks} lần"]
        for row in self.readings:
            when = "trước khi bấm" if not row["after_click"] else f"sau lần {row['after_click']}"
            opts = f"{'; '.join(row['opts'])}; {row['skill']}" if row["opts"] else "không đọc được"
            lines.append(f"{when}: {opts} → {'ĐẠT' if row['match'] else row['issue'] or 'chưa đạt'}")
        done = bool(self.readings) and not self.readings[-1]["issue"] and self.readings[-1]["after_click"] == self.clicks
        why = self.guard.reason or self.reason or ("đạt bộ lọc" if done and self.readings[-1]["match"] else "")
        ok = done and not self.guard.reason and (self.readings[-1]["match"] or self.clicks == self.app.config.max_clicks)
        return "XONG" if ok else "DỪNG GIỮA CHỪNG", ". ".join(lines) + f". Lý do dừng: {why or 'không rõ'}"


def listen_for_stop(guard: Guard):
    """Ctrl+C, đóng cửa sổ lệnh, và các phím dừng của tool. Trả về hàm gỡ."""
    import win32api
    from pynput import keyboard

    def console(event):
        guard.stop("Ctrl+C" if event in (0, 1) else "đóng cửa sổ lệnh")
        if event not in (0, 1):
            time.sleep(4)  # Windows cắt tiến trình ngay khi hàm này trả về: để luồng chính kịp gỡ hook.
        return True

    def pressed(key):
        name = getattr(key, "name", "")
        if name in STOP_KEYS:
            guard.stop(f"phím {name.upper()}")

    try:
        win32api.SetConsoleCtrlHandler(console, True)
    except Exception:
        pass  # Không có cửa sổ lệnh: vẫn còn phím dừng.
    listener = keyboard.Listener(on_press=pressed)
    listener.daemon = True
    listener.start()
    return listener.stop


def run(app_module, args) -> int:
    """Chạy trên luồng chính (Tk). 0 = xong đúng ý, 1 = từ chối hoặc dừng giữa chừng."""
    import os

    import win_input
    from app_logger import LOGS_DIR

    mode = "bam_that" if args.real else "xem_truoc"
    report = Printed(LOGS_DIR / "ThuThat" / f"{datetime.datetime.now():%Y%m%d_%H%M%S}_{args.part}_{mode}")
    report.save()
    print(f"Kết quả: {report.folder}", flush=True)
    kind = WeaponTrial if args.part == "vu-khi" else BagTrial
    title = f"{'BẤM THẬT' if args.real else 'XEM TRƯỚC (không bấm)'} {kind.TITLE}"
    guard = Guard(args.pid, args.name, report)
    root, app = open_app(app_module, args.pid, report, allow=kind.ALLOW if args.real else ())
    # Cấu hình chỉ nằm trong bộ nhớ: không ghi đè file nào, không đọc lại config.json cạnh exe.
    for name in ("save", "save_weapon_hover_mode", "save_weapon_capture_mode", "refresh_scan_region"):
        setattr(type(app.config), name, lambda self, *_a, **_kw: None)
    type(app.bag_tab.config).save = lambda self, *_a, **_kw: None
    trial = (WeaponTrial(app_module, app, guard, report, args.item, args.material) if kind is WeaponTrial
             else BagTrial(app, guard, report, refused=Refused, resume=args.resume))
    remove_keys = listen_for_stop(guard)
    start = time.perf_counter()

    def halt(reason: str) -> None:
        app._stop_event.set()
        root.after(0, app.stop_auto, reason)

    guard.on_stop = halt

    def too_long() -> None:
        report.save(f"QUÁ {kind.HARD_S:.0f} GIÂY: đã buộc dừng sau {trial.clicks} lần bấm.")
        close_hooks()
        os._exit(3)

    def watch() -> None:
        if app._running:
            root.after(100, watch)
        else:
            worker = app._worker_thread
            threading.Thread(target=lambda: (worker and worker.join(5), root.after(0, root.quit)), daemon=True).start()

    def begin() -> None:
        try:
            guard.check(app.game_target.resolve_hwnd())
            app.start_auto()
        except Exception as exc:
            guard.stop(str(exc))
        if not app._running:
            trial.reason = trial.reason or "F9 không chạy (xem nhatky.txt)"
        watch()

    def pause() -> None:
        report.note(f"Xem trước đạt mọi điều kiện. Bắt đầu bấm sau {PAUSE_S:g} giây, F12 để dừng.")
        guard.stopped.wait(PAUSE_S)
        guard.check(app.game_target.resolve_hwnd())

    def prepare() -> None:
        go = False
        try:
            win_input.enable_thread_dpi_awareness()
            hwnd = app.game_target.resolve_hwnd()
            if not hwnd:
                raise Refused(f"Không thấy cửa sổ xajh.exe có PID {args.pid}.")
            guard.check(hwnd)
            app.ocr.ensure_loaded()
            # Nạp chương trình và OCR mất tới 26 giây (log 24/12), nên giới hạn chạy tính từ lúc nạp xong.
            loading.cancel()
            for timer in timers:
                timer.start()
            go = trial.work(hwnd, args.real, pause)
            if not args.real:
                report.result(title, "XEM XONG", "Chưa bấm gì. Thêm --bam-that để bấm thật.")
        except Exception as exc:
            if trial.armed:
                trial.reason = str(exc)
                report.note(f"DỪNG: {exc}")
            else:
                report.result(title, "TỪ CHỐI", f"{exc} Chưa bấm gì.")
        root.after(0, begin if go else root.quit)

    timers = [threading.Timer(kind.TOTAL_S, guard.stop, (f"quá {kind.TOTAL_S:.0f} giây",)),
              threading.Timer(kind.HARD_S, too_long)]
    loading = threading.Timer(kind.HARD_S, too_long)
    for timer in (loading, *timers):
        timer.daemon = True
    loading.start()
    try:
        trial.configure(copy_config(args.config, report.folder, kind.CONFIG))
        threading.Thread(target=prepare, daemon=True).start()
        root.mainloop()
    except Exception as exc:
        report.result(title, "TỪ CHỐI", f"{exc} Chưa bấm gì.")
    try:
        root.update()
    except Exception:
        pass
    remove_keys()
    close_hooks(note=report.note, pid=args.pid)
    for timer in (loading, *timers):
        timer.cancel()
    if trial.armed:
        report.result(title, *trial.summary())
    report.save(f"Hết sau {time.perf_counter() - start:.0f} giây, đã bấm {trial.clicks} lần, đã gỡ hook.")
    print((report.folder / "ketqua.txt").read_text(encoding="utf-8"), flush=True)
    return 0 if all(v in ("XONG", "XEM XONG") for v, _t in report.results.values()) else 1
