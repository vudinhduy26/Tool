"""Một lần mua ở Shop J, tự phục hồi khi trục trặc TRƯỚC khi bấm Mua. Chỉ dùng cùng rê ảo và bộ tìm khung Frida.

Mỗi vòng làm lại từ đầu: đóng hộp Mua còn sót, kiểm Shop J, mở hộp đúng món, gõ số từng chữ số và thấy game nhận rồi mới gõ
tiếp. Trục trặc thì đóng hộp và làm vòng khác, tối đa ROUNDS vòng.

Nút Mua chỉ được bấm MỘT lần trong đời đối tượng này, khi hộp vẫn là hộp vừa mở cho đúng món và ô số lượng đang đúng số.
Từ lúc đó không còn vòng nào nữa: chỉ chờ 'Dùng' tăng đúng số. Không tăng đúng thì báo, không bấm lại, vì có thể mua đúp.

Phím thật của người dùng: game giữ 3 phím số mà ô vẫn trống (25/12 12:29) vì ô chỉ nhận chữ số, còn Windows đổi phím số
thành ký tự khác khi Shift đang giữ. Nên phím nào không hiện thì gửi lại bằng WM_CHAR.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

import layout_source as layout
from bag_cursorless import VK_BACK, VK_DELETE
from fast_destroy import Stopped, question_boxes
from quantity_source import StopProbe
from tooltip_text import clean_text

ROUNDS = 3          # Số vòng làm lại từ đầu.
TYPINGS = 3         # Số lần xóa rồi gõ trong một vòng.
OPEN_S = 3.0        # Chờ hộp Mua hoặc Shop J hiện ra, hộp Mua đóng lại.
EFFECT_S = 0.8      # Chờ một phím có tác dụng trong ô số lượng.
ARRIVE_S = 20.0     # Chờ 'Dùng' tăng đúng số sau khi bấm Mua.
POLL_S = 0.03
MISSES = 60         # Số lần hỏi liền không thấy game vẽ ô số lượng thì coi là hộp đã đóng (khoảng 2 s).


class NotBought(ValueError):
    """Dừng khi chưa bấm Mua."""


class Unconfirmed(ValueError):
    """Đã bấm Mua một lần nhưng không xác nhận được."""


class Retry(Exception):
    """Trục trặc trước khi bấm Mua: làm lại được."""


def item_name(text: str) -> str:
    return "".join(" ".join(clean_text(text)).split()).casefold()


class Purchase:
    def __init__(self, reader, cursorless, open_quantity: Callable, target, qty: int, *, usage: Callable,
                 stopped: Callable[[float], bool], mouse_away: Callable[[], bool], log: Callable[[str], None],
                 diagnose: Callable[[], str] = lambda: "", open_shop: Optional[Callable[[], None]] = None,
                 clock: Callable[[], float] = time.monotonic):
        """target: nút Mua của món trong Shop J (layout.shop_buy). usage(): (đang dùng, sức chứa) của Túi B hoặc None. open_shop: bấm phím mở Shop J; None là không được tự mở."""
        self._reader, self._input, self._open_quantity = reader, cursorless, open_quantity
        self._target, self._name_row = target, target.control.replace("Btn_Buy", "Txt_Name")
        self._text, self._qty = str(int(qty)), int(qty)
        self._usage, self._stopped, self._mouse_away, self._log = usage, stopped, mouse_away, log
        self._diagnose, self._open_shop, self._clock = diagnose, open_shop, clock
        self._popup = self._name = None
        self._by_char = False  # Đã có phím không ra chữ số: gửi thẳng ký tự.
        self.pressed = False
        self._confirm = True

    # ---- dùng chung ----

    def _wait(self, seconds: float = 0.0) -> None:
        if self._stopped(seconds):
            raise Stopped

    def _hidden(self, why) -> None:
        self._reader.paused += self._reader.on_hidden(why)

    def _redrawn(self) -> bool:
        """Lâu không thấy game vẽ ô số lượng: bộ tìm khung chờ nếu game đang khựng. False: hộp đã đóng."""
        return self._popup_shown(self._reader.snapshot())

    def _left(self, seconds: float) -> Callable[[], bool]:
        """Hàm cho biết còn trong `seconds` giây không, không tính lúc cửa sổ ẩn hay game khựng."""
        end, paused = self._clock() + seconds, self._reader.paused
        return lambda: self._clock() < end + self._reader.paused - paused

    def _until(self, ready, seconds: float):
        """Bản chụp đầu tiên mà ready(bản chụp) đúng; None khi hết giờ. Không tính lúc cửa sổ ẩn hay game khựng."""
        left = self._left(seconds)
        while True:
            self._wait()
            snap = self._reader.snapshot()
            if ready(snap):
                return snap
            if not left():
                return None
            self._wait(POLL_S)

    def _click(self, target) -> None:
        if self._mouse_away():
            raise Stopped
        point = self._reader.point(target, self._wait)
        self._wait()
        self._input.click(point)

    @staticmethod
    def _popup_shown(snap) -> bool:
        return bool(snap.shown("popup"))

    # ---- các bước trước khi bấm Mua ----

    def close_leftover(self) -> None:
        """Hộp Mua còn mở từ lần trước: báo rồi đóng. Không đóng được thì ném NotBought."""
        try:
            if self._popup_shown(self._reader.snapshot()):
                self._log("⚠ [Mua] Hộp Mua còn mở từ lần chạy trước → đóng bằng nút X của game trước khi làm tiếp.")
                self._close_popup()
        except Retry as exc:
            raise NotBought(f"[Mua] Hộp Mua còn mở từ lần trước và chưa đóng được: {exc}. Hãy tự đóng hộp đó rồi chạy lại") from exc

    def buy(self, *, confirm: bool = True) -> Optional[tuple[int, int]]:
        """Mua một lần; trả 'Dùng' sau khi đồ về đủ. confirm=False: chỉ thử nhập số rồi đóng hộp, không bấm Mua."""
        try:
            return self._buy(confirm)
        except Stopped:
            if self.pressed:
                self._log("⚠ [Mua] Bị dừng khi ĐÃ bấm Mua một lần mà chưa thấy đủ đồ về. Hãy xem túi và Nguyên Bảo trước khi "
                          "chạy lại, để không mua đúp.")
            raise
        except (NotBought, Unconfirmed):
            raise
        except Exception as exc:
            if not self.pressed:
                raise
            raise Unconfirmed(f"[Mua] Đã bấm Mua MỘT lần rồi không theo dõi tiếp được: {str(exc).rstrip('.')}. Chưa rõ mua được "
                              "chưa nên KHÔNG bấm Mua lần hai, để không mua đúp. Hãy xem túi và Nguyên Bảo rồi chạy lại") from exc

    def _buy(self, confirm):
        self._confirm = confirm
        before = self._room() if confirm else None
        reasons = []
        for number in range(1, ROUNDS + 1):
            try:
                self._log(f"[Mua] Vòng {number}/{ROUNDS}: mua {self._qty} món ở {self._target}.")
                self._prepare(before)
                self._open()
                with self._open_quantity() as box:
                    box.on_hidden = self._reader.on_hidden and self._hidden
                    box.on_quiet = self._reader.on_stalled and self._redrawn
                    self._fill(box)
                    if confirm:
                        self._press(box)
                break
            except (Retry, StopProbe) as exc:
                if self.pressed:
                    break  # Đã bấm: chỉ còn chờ đồ về.
                reasons.append(str(exc).rstrip("."))
                self._log(f"⚠ [Mua] Vòng {number}/{ROUNDS} chưa xong: {reasons[-1]}. Chưa bấm Mua. {self._diagnose()}")
        else:
            try:
                self._close_popup()
            except (Retry, StopProbe) as exc:
                reasons.append(str(exc).rstrip("."))
            raise NotBought(f"[Mua] Đã làm lại {ROUNDS} vòng mà chưa nhập được số lượng: {'; '.join(dict.fromkeys(reasons))}. "
                            "CHƯA bấm Mua")
        if not confirm:
            self._close_popup()
            return before
        return self._arrived(before)

    def _room(self) -> tuple[int, int]:
        usage = self._usage()
        self._wait()
        if usage is None:
            raise NotBought("[Mua] Không đọc được 'Dùng' của Túi B nên không biết đồ có về không. CHƯA bấm Mua")
        used, total = usage
        if total - used < self._qty and used:
            raise NotBought(f"[Mua] Túi B {used}/{total} chỉ còn {total - used} ô trống, cần {self._qty}. CHƯA bấm Mua")
        return used, total

    def _prepare(self, before) -> None:
        """Không có hộp nào còn sót, Shop J đang mở, túi vẫn như lúc bắt đầu."""
        snap = self._until(lambda _snap: True, 0)
        if boxes := question_boxes(snap):
            raise NotBought(f"[Mua] Game đang hiện hộp hỏi {', '.join(boxes)}. CHƯA bấm Mua")
        if (held := snap.held()) is not None:
            raise NotBought(f"[Mua] Chuột trong game đang cầm món của {layout.held_title(held)}. CHƯA bấm Mua")
        if self._popup_shown(snap):
            self._log("[Mua] Hộp Mua còn mở từ trước → đóng bằng nút X của game rồi mở lại.")
            self._close_popup()
            snap = self._reader.snapshot()
        if not snap.shown("shop"):
            if self._open_shop is None:
                raise NotBought("[Mua] Shop J không mở. Hãy mở Shop J đúng trang có món cần mua (hoặc tick 'Tự bấm J') rồi "
                                "chạy lại. CHƯA bấm Mua")
            self._log("[Mua] Shop J chưa mở → bấm phím J.")
            self._open_shop()
            if self._until(lambda s: s.shown("shop") and s.shown("shop_list"), OPEN_S) is None:
                raise Retry("bấm phím J mà Shop J không hiện")
        usage = self._usage() if self._confirm else before
        self._wait()
        if usage != before:
            raise NotBought(f"[Mua] 'Dùng' của Túi B đổi từ {before} sang {usage} khi chưa mua. CHƯA bấm Mua")

    def _close_popup(self) -> None:
        for attempt in (1, 2, 3):
            if not self._popup_shown(self._reader.snapshot()):
                return
            self._click(layout.CLOSE)
            if self._until(lambda s: not self._popup_shown(s), OPEN_S / 2) is not None:
                self._log("[Mua] Đã đóng hộp Mua.")
                return
        raise Retry("đã bấm nút X 3 lần mà hộp Mua chưa đóng")

    def _open(self) -> None:
        self._click(self._target)
        snap = self._until(self._popup_shown, OPEN_S)
        if snap is None:
            raise Retry(f"bấm {self._target} mà hộp Mua không hiện")
        self._popup = snap.dialog("popup")["id"]
        # Tên món trong hộp có thể được game điền sau hộp một khung hình.
        wanted = item_name(snap.label("shop_list", self._name_row))
        snap = (self._until(lambda s: item_name(s.label("popup", "Txt_Name")) == wanted, 1.0) if wanted else None) or \
            self._reader.snapshot()
        self._name = item_name(snap.label("popup", "Txt_Name"))
        if wanted and self._name and wanted != self._name:
            raise Retry("hộp Mua đang ghi tên món khác với món vừa bấm trong Shop J")
        self._log("[Mua] Hộp Mua đã mở, " + ("đúng tên món trong Shop J." if wanted and self._name else
                                            "không đọc được tên món; hộp này hiện ra ngay sau cú bấm vào món."))

    def _focus(self, box) -> None:
        for _attempt in (1, 2, 3):
            if box.now(self._wait)[1]:
                return
            self._click(layout.QUANTITY)
            left = self._left(EFFECT_S)
            while left():
                if box.now(self._wait)[1]:
                    return
        raise Retry("đã bấm ô số lượng 3 lần mà ô không có tiêu điểm")

    def _effect(self, box, send, was: str) -> str:
        """Gửi một phím rồi chờ chữ trong ô khác `was`; trả chữ trong ô lúc đó."""
        self._wait()
        send()
        left = self._left(EFFECT_S)
        while True:
            text = box.now(self._wait)[0]
            if text != was or not left():
                return text

    def _key(self, vk: int) -> Callable:
        return lambda: self._input.key(vk, self._input.last_point)

    def _char(self, ch: str) -> Callable:
        return lambda: self._input.key_char(ch, self._input.last_point)

    def _clear(self, box) -> None:
        for _press in range(12):
            self._focus(box)
            text = box.now(self._wait)[0]
            if not text and not box.now(self._wait)[0]:
                return
            for send in (self._key(VK_BACK), self._key(VK_DELETE), self._char("\b")):
                if not text or self._effect(box, send, text) != text:
                    break
            else:
                raise Retry(f"phím xóa không có tác dụng, ô số lượng vẫn là '{text}'")
        raise Retry("xóa mãi mà ô số lượng chưa trống")

    def _type(self, box) -> str:
        """Gõ từng chữ số. Rỗng nếu ô đang đúng số; nếu không là lý do."""
        done = ""
        for digit in self._text:
            self._focus(box)
            text = box.now(self._wait)[0]
            if text == done:
                text = self._effect(box, self._char(digit) if self._by_char else self._key(ord(digit)), done)
            if text == done and not self._by_char:
                self._by_char = True
                self._log(f"[Mua] Phím số thứ {len(done) + 1} không ra chữ số trong ô → gửi lại bằng ký tự. {self._diagnose()}")
                self._focus(box)
                text = box.now(self._wait)[0]
                if text == done:
                    text = self._effect(box, self._char(digit), done)
            if text != done + digit:
                return f"đang gõ '{done + digit}' mà ô là '{text}'"
            done = text
        return self._wrong(box)

    def _wrong(self, box) -> str:
        """Rỗng nếu hai lần game vẽ liên tiếp ô đều đúng số."""
        for _look in (1, 2):
            if (text := box.now(self._wait)[0]) != self._text:
                return f"ô số lượng là '{text}', cần '{self._text}'"
        return ""

    def _fill(self, box) -> None:
        box.locate(self._wait)
        spot = self._reader.point(layout.QUANTITY, self._wait)
        if not box.contains(spot):
            raise Retry("hai cách tìm ô số lượng không khớp")
        for attempt in range(1, TYPINGS + 1):
            self._clear(box)
            why = self._type(box)
            if not why:
                self._log(f"[Mua] Ô số lượng đã đúng {self._text}, gõ lần {attempt}.")
                return
            self._log(f"⚠ [Mua] Gõ lần {attempt}/{TYPINGS} chưa đúng: {why} → xóa rồi gõ lại. {self._diagnose()}")
        raise Retry(f"gõ {TYPINGS} lần mà ô số lượng chưa đúng ({why})")

    # ---- bấm Mua đúng một lần ----

    def _press(self, box) -> None:
        if self.pressed:
            raise Unconfirmed("[Mua] Đã bấm Mua một lần, không bấm nữa")
        if self._mouse_away():
            raise Stopped
        away = self._reader.point(layout.QUANTITY, self._wait)
        point = self._reader.point(layout.CONFIRM, self._wait)
        self._input.move(point)
        while True:
            paused = self._reader.paused
            snap = self._reader.snapshot()
            if snap.dialog("popup")["id"] != self._popup or item_name(snap.label("popup", "Txt_Name")) != self._name:
                raise Retry("hộp Mua không còn là hộp của món vừa mở")
            if boxes := question_boxes(snap):
                raise NotBought(f"[Mua] Game hiện hộp hỏi {', '.join(boxes)}. CHƯA bấm Mua")
            if snap.spot(layout.CONFIRM)[0] != point:
                raise Retry("nút Mua vừa dời hoặc vừa bị che")
            if why := self._wrong(box):
                raise Retry(f"ngay trước khi bấm Mua, {why}")
            if self._mouse_away():
                raise Stopped
            # Cửa sổ vừa ẩn rồi hiện lại, game vừa khựng, hoặc vừa chờ chuột thật: mọi điều trên phải kiểm lại.
            if self._reader.paused == paused and box.now(self._wait)[0] == self._text:
                break
        self._wait()
        self._log(f"[Mua] Đúng hộp, đúng số {self._text} → bấm Mua một lần tại {point} px.")
        self.pressed = True
        box.on_hidden = box.on_quiet = None  # Đang giữ nút thì không chờ cửa sổ hiện lại hay game vẽ lại: bỏ cú bấm.
        try:
            if not self._input.press_checked(point, away, lambda: box.now(self._wait)[0] == self._text):
                self._log("⚠ [Mua] Số trong ô đổi đúng lúc đang nhấn nút Mua → nhả chuột ngoài nút để không mua sai số. Vẫn "
                          "không bấm lại, chỉ chờ xem đồ có về không.")
        except Stopped:
            raise
        except Exception as exc:
            self._log(f"⚠ [Mua] Lỗi trong lúc bấm Mua ({exc}). Không bấm lại, chỉ chờ xem đồ có về không.")

    def _arrived(self, before) -> tuple[int, int]:
        used, total = before
        wanted = min(used + self._qty, total)
        start, paused, seen = self._clock(), self._reader.paused, before
        while True:
            usage = self._usage()
            self._wait()
            now = self._clock() - start - (self._reader.paused - paused)
            if usage is not None and usage != seen:
                self._log(f"[Mua] Sau {now:.1f} s: 'Dùng' {seen[0]} → {usage[0]}, cần {wanted}.")
                seen = usage
            if usage == (wanted, total):
                break
            boxes = question_boxes(self._reader.snapshot())
            if boxes and seen == before:
                raise Unconfirmed(f"[Mua] Đã bấm Mua MỘT lần, game hiện hộp {', '.join(boxes)} (có thể không đủ tiền). KHÔNG "
                                  "bấm Mua nữa. Hãy xem game rồi chạy lại")
            if now >= ARRIVE_S:
                raise Unconfirmed(f"[Mua] Đã bấm Mua MỘT lần, sau {now:.0f} s 'Dùng' là {seen[0]}/{seen[1]}, cần {wanted}. Chưa rõ "
                                  "mua được chưa nên KHÔNG bấm Mua lần hai, để không mua đúp. Hãy xem túi và Nguyên Bảo rồi "
                                  "chạy lại")
            self._wait(0.1)
        self._log(f"[Mua] Xong: 'Dùng' tăng đúng {wanted - used} món sau {now:.1f} s.")
        try:
            if self._popup_shown(self._reader.snapshot()):
                self._close_popup()
        except (Retry, StopProbe) as exc:
            raise NotBought(f"[Mua] Đồ đã về đủ, nhưng {exc}. Hãy tự đóng hộp Mua rồi chạy lại") from exc
        return usage
