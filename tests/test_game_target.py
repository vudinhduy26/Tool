import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import win_input
from app import AutoTayLuyenApp
from bag_filter_tab import BagFilterTab
from game_target import GameProcess, GameTarget, list_game_processes
from tu_linh_tab import TuLinhTab

GAME_A = r"D:\ngich\TNGH_FREE\Client\bin\xajh.exe"
GAME_B = r"D:\ngich\TNGH\bin\xajh.exe"


def game(pid, exe=GAME_A, hwnd=None):
    return GameProcess(pid, exe, hwnd or pid * 10, f"LouLx Game {pid}", (1581, 900))


class ListProcessesTests(unittest.TestCase):
    def test_lists_each_xajh_process_once_with_its_largest_window(self):
        windows = [(11, "Launcher"), (20, "LouLx Game"), (21, "IME"), (30, "LouLx Game 2"), (40, "Chrome")]
        pids = {11: 1, 20: 2, 21: 2, 30: 3, 40: 4}
        paths = {1: r"D:\x\Launcher.exe", 2: GAME_A, 3: GAME_B, 4: r"C:\chrome.exe"}
        sizes = {20: (1581, 900), 21: (10, 10), 30: (800, 600)}
        games = list_game_processes(windows=lambda: windows, pid_of=pids.get, path_of=paths.get,
                                    size_of=lambda h: sizes.get(h, (0, 0)))
        self.assertEqual([(g.pid, g.hwnd, g.exe) for g in games], [(2, 20, GAME_A), (3, 30, GAME_B)])


class GameTargetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "game_target.json"
        self.games = [game(2816, GAME_A), game(16872, GAME_B)]

    def target(self, **kwargs):
        return GameTarget.load(self.path, processes=lambda: list(self.games), auto_detect=lambda: 999, **kwargs)

    def test_empty_selection_keeps_auto_detect(self):
        target = self.target()
        self.assertFalse(target.selected)
        self.assertEqual(target.resolve_hwnd(), 999)

    def test_selected_pid_is_used_and_saved(self):
        target = self.target()
        target.select(self.games[1])
        self.assertEqual(target.resolve_hwnd(), 168720)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {"pid": 16872, "exe": GAME_B, "box": ""})
        self.assertEqual(self.target().resolve_hwnd(), 168720)
        target.select(None)
        self.assertEqual(self.target().resolve_hwnd(), 999)

    def test_restarted_game_is_found_again_by_exe_path_only_when_unique(self):
        target = self.target()
        target.select(self.games[0])
        self.games[0] = game(5000, GAME_A)  # Game A mở lại với PID mới.
        self.assertEqual(target.resolve_hwnd(), 50000)
        self.assertEqual(target.pid, 5000)
        # PID 5000 thoát, có hai game mới cùng đường dẫn: không đoán.
        self.games = [g for g in self.games if g.pid != 5000] + [game(6000, GAME_A), game(7000, GAME_A)]
        self.assertIsNone(target.resolve_hwnd())

    def test_reused_pid_of_another_install_is_not_taken(self):
        target = self.target()
        target.select(self.games[0])
        # Game A thoát; Windows cấp lại PID 2816 cho game ở thư mục khác (nhân vật khác).
        self.games = [game(2816, GAME_B), game(16872, GAME_B)]
        self.assertIsNone(target.resolve_hwnd())
        self.games.append(game(31600, GAME_A))  # Game A mở lại: nhận đúng game A theo đường dẫn exe.
        self.assertEqual(target.resolve_hwnd(), 316000)

    def test_selected_game_gone_never_falls_back_to_another_game(self):
        target = self.target()
        target.select(self.games[0])
        self.games = [game(16872, GAME_B)]
        self.assertIsNone(target.resolve_hwnd())
        self.assertIn("KHÔNG thấy game PID 2816", target.describe())


class DefaultTargetTests(unittest.TestCase):
    def tearDown(self):
        win_input.set_default_game_target(None)

    def test_find_tngh_game_hwnd_follows_the_selected_game(self):
        with patch("win_input.auto_detect_tngh_game_hwnd", return_value=111):
            self.assertEqual(win_input.find_tngh_game_hwnd(), 111)
            win_input.set_default_game_target(Mock(selected=False))
            self.assertEqual(win_input.find_tngh_game_hwnd(), 111)
            win_input.set_default_game_target(Mock(selected=True, resolve_hwnd=Mock(return_value=None)))
            self.assertIsNone(win_input.find_tngh_game_hwnd())  # Không bắt nhầm game khác.
            win_input.set_default_game_target(Mock(selected=True, resolve_hwnd=Mock(return_value=222)))
            self.assertEqual(win_input.find_tngh_game_hwnd(), 222)


class TabTargetTests(unittest.TestCase):
    def test_tabs_resolve_their_own_game_target(self):
        target = Mock(resolve_hwnd=Mock(return_value=264176))
        bag = object.__new__(BagFilterTab)
        bag.game_target = target
        tulinh = object.__new__(TuLinhTab)
        tulinh.game_target = target
        with patch("bag_filter_tab.find_tngh_game_hwnd", return_value=1), patch("tu_linh_tab.find_tngh_game_hwnd",
                                                                                 return_value=1):
            self.assertEqual(bag._resolve_game_hwnd(), 264176)
            self.assertEqual(tulinh._find_game_hwnd(), 264176)

    def test_weapon_tab_uses_the_selected_game_over_its_window_list(self):
        app = object.__new__(AutoTayLuyenApp)
        app._window_map = {"Khác  [ID:5]": 5}
        app.game_target = Mock(selected=True, resolve_hwnd=Mock(return_value=264176), describe=Mock(return_value="x"))
        with patch("app.is_tngh_game_window", side_effect=lambda h: h == 264176):
            self.assertEqual(app._weapon_hwnd("Khác  [ID:5]"), 264176)
        app.game_target.resolve_hwnd.return_value = None
        with patch("app.is_tngh_game_window", return_value=False):
            with self.assertRaisesRegex(ValueError, "Không thấy game đã chọn"):
                app._weapon_hwnd("Khác  [ID:5]")

    def test_tabs_sharing_a_target_share_its_session_lock(self):
        target = GameTarget(path=Path(tempfile.gettempdir()) / "unused.json")
        with patch("bag_filter_tab.BagFilterConfig.load"), patch.object(BagFilterTab, "_build_ui"), \
                patch.object(BagFilterTab, "_load_config_to_ui"), patch("bag_filter_tab.ttk.Frame.__init__"):
            bag = BagFilterTab(Mock(), Mock(), Mock(), game_target=target)
        self.assertIs(bag._session_lock, target.session_lock)


if __name__ == "__main__":
    unittest.main()
