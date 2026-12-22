"""Hồi quy 2 lỗi trong log 22/12: (1) lần đọc đầu hết giờ khi game dựng tooltip muộn rồi thử lại xóa mất chuỗi;
(2) lần bấm Test trùng ở Tứ Linh xóa phiên WGC đang chạy."""
import threading
import unittest
from unittest.mock import Mock, patch

import frida_tooltip as ft
from bag_cursorless import SESSION_LOCK
from tu_linh_tab import TuLinhConfig, TuLinhTab

W1 = ("^1EFF00^6ab3ffNgoại Công + 1350\rToàn bộ điểm tư chất + 223\r^1EFF00Sinh Lực + 5957\rThể Phách + 206\r"
      "Kháng Hỏa + 20%\rCương Trực + 664\rGiảm kháng Thổ + 21%\r^9287ffSinh Lực + 5%\rLực Đạo + 223\r"
      "Thể Phách + 221\r^1EFF00[Hoa Sơn]Già Nguyệt+1")
W2 = W1.replace("Sinh Lực + 5957", "Sinh Lực + 6001")


class LateGame:
    """Game giả có đồng hồ ảo. Tooltip chỉ được dựng khi chuột VÀO biểu tượng từ ngoài (rê tại chỗ không dựng lại);
    lần dựng xảy ra sau `delays[k]` giây. Chụp ảnh xác nhận tốn `capture_s` giây (như WGC thật)."""

    def __init__(self, delays, desc=W1, capture_s=0.2, sticky=False):
        self.t = 0.0
        self.delays = list(delays)
        self.desc = desc
        self.capture_s = capture_s
        self.sticky = sticky          # True: tooltip không tắt khi rê ra (vd chỗ trống vẫn nằm trên món khác)
        self.open = False
        self.build_at = None
        self.built = False
        self.records = []
        self.arms = []
        self.pid = 31600
        self.attached = True

    # --- thời gian ---
    def clock(self):
        return self.t

    def advance(self, s):
        self.t += max(s, 0.01)
        if self.build_at is not None and not self.built and self.t >= self.build_at:
            self.built = True
            self.records.append({"out": self.desc})  # Game dựng chuỗi vào đúng lúc này, dù tool có đang hỏi hay không.

    def wait(self, s):
        self.advance(s)
        return False

    # --- game ---
    def hover(self):
        if not self.open:
            self.open = True
            self.built = False
            self.build_at = self.t + self.delays.pop(0)

    def neutral(self):
        if not self.sticky:
            self.open, self.build_at, self.built = False, None, False

    def shows_tooltip(self):
        self.advance(self.capture_s)
        return self.open and self.built, object()

    # --- TooltipTextReader giả ---
    def attach(self, hwnd):
        return "ok"

    def arm(self, clear=True):
        self.arms.append(clear)
        if clear:
            self.records = [{"out": "Mục tiêu: Thành Lạc Dương"}]

    def take(self):
        return {"records": list(self.records)}


def read(game, *, neutral=True, previous_key=None, deadline_s=0.0):
    reader = ft.FridaTabReader("Thử", Mock(), reader_factory=lambda: game, pid_of=lambda hwnd: 31600)
    reader.ensure(1)
    with patch("app_logger.LOGS_DIR", __import__("pathlib").Path(__import__("tempfile").gettempdir())):
        return reader.read(1, game.hover, wait=game.wait, clock=game.clock,
                           parse=lambda records: ft.parse_latest(records, opt_count=5, need_skill=True),
                           shows_tooltip=game.shows_tooltip, neutral=game.neutral if neutral else None,
                           previous_key=previous_key, deadline_s=deadline_s)


class LateTooltipTests(unittest.TestCase):
    def test_log_case_build_lands_during_confirmation_capture_is_kept(self):
        # 22/12 11:11:27: lần 1 hết giờ khi tooltip chưa hiện; game dựng ngay sau đó (lúc đang chụp xác nhận);
        # lần 2-3 tooltip đã hiện nhưng chỉ còn 1 và 55 chuỗi vì arm() đã xóa mất bản dựng.
        game = LateGame([ft.FIRST_TIMEOUT_S + 0.1])
        result = read(game, neutral=False)
        self.assertTrue(result.ok, result.problem)
        self.assertEqual(result.item.skill, "[Hoa Sơn]Già Nguyệt+1")
        self.assertEqual(game.arms, [True, False])  # Lần thử lại KHÔNG xóa chuỗi khi không xác nhận được tooltip đã tắt.
        self.assertEqual(len(result.attempts), 2)

    def test_old_behaviour_reproduces_the_failure(self):
        # Kiểm chứng nguyên nhân: nếu mọi lần thử đều xóa chuỗi (như bản 1e291e9) thì cùng kịch bản thất bại.
        game = LateGame([ft.FIRST_TIMEOUT_S + 0.1])
        real_arm = game.arm
        game.arm = lambda clear=True: real_arm(True)
        result = read(game, neutral=False)
        self.assertFalse(result.ok)
        self.assertIn("không bắt được tooltip", result.problem)

    def test_retry_from_closed_tooltip_reads_a_fresh_build(self):
        game = LateGame([ft.FIRST_TIMEOUT_S + 2.0, 0.6])  # Lần 1 quá muộn; rê ra chỗ trống rồi vào lại thì dựng sau 0,6 s.
        result = read(game)
        self.assertTrue(result.ok, result.problem)
        self.assertEqual(game.arms, [True, True])
        self.assertIs(result.attempts[1]["closed_before"], True)
        self.assertIn("trước khi rê: đã tắt", ft.describe_read("Vũ Khí", result))

    def test_first_attempt_waits_longer(self):
        game = LateGame([2.5])  # Muộn hơn 2 s cũ nhưng trong 3 s mới.
        result = read(game)
        self.assertTrue(result.ok)
        self.assertEqual(len(result.attempts), 1)

    def test_tooltip_not_closing_never_accepts_the_old_result(self):
        old = ft.parse_item(W1, opt_count=5, need_skill=True).key
        game = LateGame([0.6, 0.6, 0.6], sticky=True)  # Kết quả sau khi bấm vẫn y hệt trước khi bấm.
        result = read(game, previous_key=old, deadline_s=1.0)
        self.assertFalse(result.ok)
        self.assertIn("kết quả cũ", result.problem)
        self.assertTrue(all(a["closed_before"] is False for a in result.attempts[1:]))

    def test_new_result_after_click_is_taken(self):
        old = ft.parse_item(W1, opt_count=5, need_skill=True).key
        game = LateGame([0.6], desc=W2)
        result = read(game, previous_key=old)
        self.assertTrue(result.ok)
        self.assertIn("Sinh Lực + 6001", result.item.opts)


class DuplicateTestClickTests(unittest.TestCase):
    def tab(self):
        tab = TuLinhTab.__new__(TuLinhTab)
        tab.config = TuLinhConfig(no_mouse_mode=True)
        tab._stop_event = threading.Event()
        tab._running = False
        tab._log = Mock()
        tab._log_from_thread = Mock()
        tab._find_game_hwnd = Mock(return_value=1)
        tab._check_game_window = Mock()
        tab._virtual_hook = Mock()
        return tab

    def test_refused_second_session_keeps_the_running_session_state(self):
        tab = self.tab()
        wgc, cursorless = object(), object()
        tab._wgc, tab._cursorless, tab._game_client = wgc, cursorless, (0, 0, 10, 10)  # Phiên Test đầu đang chạy.
        assert SESSION_LOCK.acquire(blocking=False)
        try:
            with patch("tu_linh_tab.frida_problem", return_value=""), patch("tu_linh_tab.wgc_problem", return_value=""), \
                    patch("tu_linh_tab.get_physical_client_rect", return_value=(0, 0, 10, 10)):
                with self.assertRaisesRegex(ValueError, "phiên Không chiếm chuột khác"):
                    with tab._cursorless_session("[Test đọc rê ảo]"):
                        pass
        finally:
            SESSION_LOCK.release()
        self.assertIs(tab._wgc, wgc)  # Trước bản sửa: None → phiên đầu báo "chỉ chụp bằng WGC trong lúc chạy…".
        self.assertIs(tab._cursorless, cursorless)

    def test_duplicate_click_is_refused_before_touching_anything(self):
        tab = self.tab()
        tab._stop_event.set()  # Phiên đầu đang được dừng.
        tab._confirm_no_mouse = Mock(return_value=True)
        assert SESSION_LOCK.acquire(blocking=False)
        try:
            with patch("tu_linh_tab.threading.Thread") as thread:
                tab._start_no_mouse_test("[Test đọc rê ảo]", Mock())
        finally:
            SESSION_LOCK.release()
        thread.assert_not_called()
        self.assertTrue(tab._stop_event.is_set())  # Không xóa cờ dừng của phiên đang chạy.
        self.assertIn("Đang có một phiên", tab._log.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
