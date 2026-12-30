"""Tab Tứ Linh hỏi game về bảng, nút và món. Game giả bật/tắt hộp như game thật; số liệu cửa sổ: log của chủ 30/12."""
import struct
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

import frida_tooltip as ft
import layout_source as layout
import test_bo_nho as bn
import tu_linh_bang as board
from config import StatRule
from layout_fakes import BUILD, FakeLayoutGame, Scene
from quantity_source import Geometry, StopProbe
from tu_linh_tab import TU_LINH_KEY_TO_NAME, TuLinhConfig, TuLinhItemProfile, TuLinhTab

WINDOW = Geometry((1604, 900), 144, 96, (158, 131), 0)
SCALE = 0.78125
OLD_POINT, NEW_POINT = (884, 864), (577, 550)  # Điểm Rèn lại cũ tool đã bấm, và điểm chủ chọn lại lúc 18:01 (px).
NAMES = ["Thanh Long Giới Chỉ", "Bạch Hổ Giới Chỉ", "Huyền Vũ Hộ Phù", "Chu Tước Hộ Phù", "Đá Thường"]
DARK = Image.new("RGB", (60, 60), "#101010")


class Game:
    """Túi B, bảng Nâng cấp trang bị và bảng Đúc lại Truyền Kỳ. Phím B và Cấp T.Bị bật/tắt như game."""

    def __init__(self, names=NAMES, *, bag=True, forge=True, tab=True, legend=True, results=()):
        self.bag, self.forge, self.tab, self.legend = bag, forge, tab, legend
        self.results, self.acts, self.worn, self.dead, self.locked = list(results), [], [], set(), False
        scene = self.scene = Scene(WINDOW, SCALE, keep=False, shop=False)
        self.boxes = {"bag": scene.bag, "hud": scene.hud}
        self.boxes["legend"] = scene.add("legend", "Win_EquipServ_LegendRebuild", (0, 0))
        self.boxes["forge"] = scene.add("forge", "Win_EquipServ_Main", (0, 0))
        host = scene.control(self.boxes["forge"], 9, *layout.HOSTS["legend"][1:])
        self.boxes["forge"]["controls"].append(host)
        size = host["rect"][2:]
        self.boxes["legend"].update(parent=self.boxes["forge"]["id"], host=host["rect"][:2], pos=host["rect"][:2],
                                    size=size, base=[int(v / SCALE + 0.5) for v in size])
        self.extra = []
        self.memory = bn.world([bn.equipment() for _ in names])
        for i, name in enumerate(names):
            self.rename(i, name)
        self.memory.u32(int(scene.bag["id"], 16) + 0x288, 0)
        for i, control in enumerate(scene.bag["controls"][:35]):
            self.memory.u32(int(control["id"], 16) + 0x12C, i)
        self.put(None)
        self.agent = FakeLayoutGame(self, 9, None)
        self.pos = WINDOW

    def rename(self, slot, name):
        self.memory.blocks[bn.ITEMS + 0x1000 * slot][0xE8:0xEC] = struct.pack("<I", bn.ESSENCE + 0x2000 + 0x100 * slot)
        self.memory.put(bn.ESSENCE + 0x2000 + 0x100 * slot, struct.pack("<I", 9001) + bn.text16(name, 0x40))

    def put(self, slot):
        self.slot = slot
        control = self.boxes["legend"]["controls"][1]
        words = (0,) * 7 if slot is None else (slot, bn.ITEMS + 0x1000 * slot, 0, slot, 0, 2, 0)
        self.memory.put(int(control["id"], 16) + 0x12C, struct.pack("<7I", *words))

    def change_opts(self, slot):
        self.memory.blocks[bn.ITEMS + 0x1000 * slot][0x18D + 0x2F] += 1

    def data(self):
        big, sub = self.boxes["forge"]["controls"][:2]
        big["label"], sub["label"], sub["shown"] = "Truyền Kỳ", "Đúc lại Truyền kỳ" if self.tab else "Đục lỗ Trang bị", True
        big["rect"][1] = int(207 * SCALE) if self.tab else int(262 * SCALE)  # Game xếp lại các thẻ theo thẻ đang mở.
        sub["rect"][1] = int(271 * SCALE) if self.tab else int(237 * SCALE)
        on = [*self.extra, *(["legend"] if self.legend else []), *(["forge"] if self.forge else []),
              *(["bag"] if self.bag else []), "hud"]
        self.scene.dialogs[:] = [self.boxes[k] if isinstance(k, str) else k for k in on]
        return self.scene.data()

    def under(self, point):
        snap = layout.Snapshot(self.data(), WINDOW)
        for target in (layout.LEGEND_CONFIRM, layout.FORGE_LEGEND, layout.FORGE_LEGEND_REBUILD, layout.BAG_FORGE,
                       *(layout.bag_cell(i) for i in range(35))):
            if (snap.shown(target.kind) and (target.kind != "legend" or self.forge)
                    and snap.frame(target).contains(point) and snap.cover_at(target, point) is None):
                return target
        return None

    # ---- thao tác của tab ----
    def _press(self, vk):
        self.acts.append("B")
        if "B" not in self.dead:
            self.bag = not self.bag

    def _click(self, x, y):
        target = self.under((x, y))
        self.acts.append(target.control if target else (x, y))
        if target is None or target.control in self.dead:
            return
        if target == layout.BAG_FORGE:
            self.forge = not self.forge
        elif target == layout.FORGE_LEGEND:
            self.tab, self.legend = True, False
        elif target == layout.FORGE_LEGEND_REBUILD and self.tab:
            self.legend = True
        elif target == layout.LEGEND_CONFIRM and self.slot is not None:
            self.agent.sent += 1
            if self.results:
                self.results.pop(0)(self)

    def _right_click(self, x, y):
        target = self.under((x, y))
        self.acts.append(("phải", target.control if target else (x, y)))
        slot = int(target.control[5:])
        if not (self.forge and self.legend):
            self.worn.append(slot)
        elif not self.locked:
            self.put(slot)

    def center(self, box, name):
        return self.scene.center(self.boxes[box], name)


class GameCase(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "xajh.exe").write_bytes(b"")
        self.path = folder / "xajh.exe"
        self.enterContext(patch("layout_source.verify"))
        self.enterContext(patch("layout_source.hashlib.sha256")).return_value.hexdigest.return_value = BUILD
        self.enterContext(patch("layout_source.geometry", return_value=WINDOW))

    def reader(self, game):
        game.agent.path = self.path
        text = SimpleNamespace(attached=True, pid=9, attach=lambda _h: "", arm=lambda **_k: None,
                               layout_reader=lambda h: layout.LayoutReader(game.agent, 9, h, BUILD))
        return ft.FridaTabReader("T", Mock(), reader_factory=lambda: text)

    @staticmethod
    def open_memory(game):
        return lambda pid, digest: (board.PieceMemory(game.memory, bn.BASE, digest), lambda: None)

    def board(self, game):
        self.logs, self.now = [], 0.0

        def wait(seconds):
            self.now += seconds
            return False
        return board.LegendBoard(self.reader(game), 1, game, wait, self.logs.append, TU_LINH_KEY_TO_NAME,
                                 "Chuột ảo của tool", memory=self.open_memory(game), clock=lambda: self.now)


class OpenTests(GameCase):
    def test_owner_log_an_open_board_is_never_touched(self):
        """17:59:15 và 18:28:50: bảng đang mở mà tool vẫn bấm B, kéo túi và bấm Cấp T.Bị."""
        for auto in (True, False):
            game = Game()
            self.board(game).open(auto)
            self.assertEqual(game.acts, [])
            self.assertTrue(game.bag and game.forge and game.legend)

    def test_pressing_the_forge_button_again_closes_the_board(self):
        """Vì sao lỗi trên làm mất bảng: Cấp T.Bị là nút bật/tắt (0xa588d0)."""
        game = Game()
        game._click(*game.center("bag", "Btn_EquipCompose"))
        self.assertFalse(game.forge)

    def test_only_the_missing_steps_are_done(self):
        cases = {
            "đóng hết": (dict(bag=False, forge=False, tab=False, legend=False),
                         ["B", "Btn_EquipCompose", "Btn_Sort3", "Btn_SubSort2"]),
            "chỉ có túi": (dict(forge=False, tab=False, legend=False), ["Btn_EquipCompose", "Btn_Sort3", "Btn_SubSort2"]),
            "bảng ở thẻ khác": (dict(tab=False, legend=False), ["Btn_Sort3", "Btn_SubSort2"]),
            "đúng thẻ lớn": (dict(legend=False), ["Btn_SubSort2"]),
            "túi đóng, bảng mở": (dict(bag=False), []),
            "bảng con còn cờ hiện": (dict(forge=False), ["Btn_EquipCompose"]),
        }
        for name, (state, acts) in cases.items():
            with self.subTest(name):
                game = Game(**state)
                self.board(game).open(True)
                self.assertEqual(game.acts, acts)
                self.assertTrue(game.forge and game.legend)

    def test_each_failed_step_stops_and_names_the_board_to_open(self):
        closed = dict(bag=False, forge=False, tab=False, legend=False)
        for dead, seen, count in (("B", "Túi B không mở", 1), ("Btn_EquipCompose", "Nâng cấp trang bị không mở", 2),
                                  ("Btn_Sort3", "thẻ Đúc lại Truyền Kỳ", 3), ("Btn_SubSort2", "bảng không mở", 4)):
            with self.subTest(dead):
                game = Game(**closed)
                game.dead.add(dead)
                with self.assertRaisesRegex(StopProbe, f"{seen}.*Hãy tự mở Túi B > Cấp T.Bị > Truyền Kỳ > Đúc lại"):
                    self.board(game).open(True)
                self.assertEqual(len(game.acts), count)  # Mỗi nút chỉ bấm một lần, không bấm tiếp bước sau.

    def test_auto_open_off_only_reports(self):
        game = Game(legend=False)
        with self.assertRaisesRegex(StopProbe, "chưa mở"):
            self.board(game).open(False)
        self.assertEqual(game.acts, [])

    def test_stop_key_while_waiting(self):
        game = Game(bag=False, forge=False, legend=False)
        found = self.board(game)
        found._wait = lambda _s: True
        with self.assertRaises(board.Stopped):
            found.open(True)

    def test_tabs_out_of_column_are_refused(self):
        for index, change in ((0, 20), (2, -9), (1, 400)):
            game = Game()
            snap = layout.Snapshot(game.data(), WINDOW)
            snap.frame(layout.FORGE_LEGEND)
            snap.dialog("forge")["controls"][0]["rect"][index] += change
            with self.assertRaises(StopProbe):
                snap.frame(layout.FORGE_LEGEND)


class PieceTests(GameCase):
    def test_finds_each_item_by_its_game_name(self):
        found = self.board(Game())
        for i, key in enumerate(TU_LINH_KEY_TO_NAME):
            index, piece = found.find(key, None)
            self.assertEqual((index, piece.name), (i, NAMES[i]))

    def test_names_may_carry_a_group_name_and_plus(self):
        found = self.board(Game())
        self.assertEqual(found.key_of("Truyền KỳThanh Long Giới Chỉ+10"), "thanh_long")
        for name in ("", "Thanh Long Hộ Phù", "Nhẫn Giới Chỉ", "Thanh Long Giới Chỉ, Bạch Hổ Giới Chỉ"):
            self.assertEqual(found.key_of(name), "")

    def test_wrong_hand_picked_cell_is_corrected_or_stops(self):
        game = Game()
        self.assertEqual(self.board(game).find("bach_ho", game.center("bag", "Item_04"))[0], 1)
        game.rename(1, "Đá Thường")
        with self.assertRaisesRegex(StopProbe, "Không thấy Bạch Hổ Giới Chỉ.*ô đã chọn đang là món 'Đá Thường'"):
            self.board(game).find("bach_ho", game.center("bag", "Item_04"))

    def test_two_of_the_same_need_a_hand_picked_cell(self):
        game = Game([*NAMES, "Bạch Hổ Giới Chỉ"])
        with self.assertRaisesRegex(StopProbe, "2 món Bạch Hổ"):
            self.board(game).find("bach_ho", None)
        self.assertEqual(self.board(game).find("bach_ho", game.center("bag", "Item_05"))[0], 5)

    def test_closed_bag_is_named(self):
        with self.assertRaisesRegex(StopProbe, "Túi B đang đóng"):
            self.board(Game(bag=False)).find("bach_ho", None)

    def test_right_click_only_when_needed_and_confirmed(self):
        game = Game()
        found = self.board(game)
        found.put(*found.find("bach_ho"), True)
        self.assertEqual((game.acts, game.slot), ([("phải", "Item_01")], 1))
        found.put(*found.find("bach_ho"), True)  # Đã nằm sẵn: không bấm lại.
        self.assertEqual(len(game.acts), 1)
        game.locked = True
        with self.assertRaisesRegex(StopProbe, "Chuột ảo của tool đã bấm.*không đưa món vào ô đúc"):
            found.put(*found.find("thanh_long"), True)

    def test_never_right_clicks_with_the_board_closed(self):
        """Bảng đóng thì chuột phải là mặc món lên người."""
        for closed in ("forge", "legend"):
            game = Game()
            found = self.board(game)
            target = found.find("bach_ho")
            setattr(game, closed, False)
            with self.assertRaisesRegex(StopProbe, "đã đóng"):
                found.put(*target, True)
            self.assertEqual((game.acts, game.worn), ([], []))

    def test_moved_bag_item_is_not_clicked(self):
        game = Game()
        found = self.board(game)
        index, piece = found.find("bach_ho")
        self.assertEqual(found.cell_point(index, piece), game.center("bag", "Item_01"))
        with self.assertRaisesRegex(StopProbe, "không còn là món"):
            found.cell_point(index + 1, piece)


class RollTests(GameCase):
    def ready(self, game, key="bach_ho", slot=1):
        game.put(slot)
        found = self.board(game)
        _index, piece = found.find(key)
        return found, piece, found.confirm(key, piece)

    def test_owner_log_old_point_is_dropped_for_the_real_button(self):
        """17:58:57, 18:00:02, 18:00:45: bấm (884,864), ngoài bảng."""
        game = Game()
        found, piece, before = self.ready(game)
        center = game.center("legend", "Btn_Confirm")
        frame = found.look().frame(layout.LEGEND_CONFIRM)
        self.assertEqual((frame.contains(OLD_POINT), frame.contains(NEW_POINT)), (False, True))
        for saved in (OLD_POINT, NEW_POINT, None):
            self.assertEqual(found.roll_point("bach_ho", piece, before, saved), center)
        self.assertEqual(sum("NGOÀI nút thật" in line for line in self.logs), 1)

    def test_covered_button(self):
        game = Game()
        found, piece, before = self.ready(game)
        x, y = (round((v - o) / 1.5) for v, o in zip(game.center("legend", "Btn_Confirm"), WINDOW.origin))
        game.extra = [game.scene.add(None, "Win_MessageBox", (x - 5, y - 5), size=(10, 10), top=True)]
        side = (game.center("legend", "Btn_Confirm")[0] + 40, game.center("legend", "Btn_Confirm")[1])
        self.assertEqual(found.roll_point("bach_ho", piece, before, side), side)  # Điểm tay trong nút và còn hở.
        for saved in (None, OLD_POINT, game.center("legend", "Btn_Confirm")):
            with self.assertRaisesRegex(StopProbe, "Win_MessageBox che"):
                found.roll_point("bach_ho", piece, before, saved)

    def test_wrong_item_changed_item_and_missing_material_stop(self):
        def other(g): g.put(0)
        def empty(g): g.put(None)
        def renamed(g): g.rename(1, "Đá Thường")
        def rolled(g): g.change_opts(1)
        def poor(g): g.scene.material(g.boxes["legend"], 3, 10)
        def shut(g): g.forge = False
        for change, text in ((other, "món khác"), (empty, "đang trống"), (renamed, "Đá Thường"), (rolled, "đã đổi sau lần đọc"),
                             (poor, r"Hết nguyên liệu Rèn lại \(3/10\)"), (shut, "đã đóng")):
            with self.subTest(change.__name__):
                game = Game()
                found, piece, before = self.ready(game)
                change(game)
                with self.assertRaisesRegex(StopProbe, text):
                    found.roll_point("bach_ho", piece, before, NEW_POINT)

    def test_unnamed_item_needs_the_name_on_its_table(self):
        game = Game()
        game.memory.u32(bn.ESSENCE + 0x2100, 5)  # Mẫu không phải của món này: bộ nhớ không cho biết tên.
        game.put(1)
        found = self.board(game)
        _index, piece = found.find("bach_ho", game.center("bag", "Item_01"))
        self.assertEqual(piece.name, "")
        found.confirm("bach_ho", piece, "Bạch Hổ Giới Chỉ+10")
        for shown in ("", "Chu Tước Hộ Phù"):
            with self.assertRaises(StopProbe):
                found.confirm("bach_ho", piece, shown)


class LoopTests(GameCase):
    """Nguyên vòng tẩy của tab, chỉ thay phần rê đọc bằng OPT giả theo món trong ô đang rê."""

    def run_loop(self, game, opts, *, active="bach_ho", auto_next=False, click_point=OLD_POINT, session=True, action=None):
        cfg = TuLinhConfig(no_mouse_mode=True, click_point=click_point, auto_next_item=auto_next, active_item=active,
                           beep_on_match=False, save_match_screenshot=False, delay_after_click=0.01, delay_between_loops=0.01)
        for key in cfg.profiles:
            cfg.profiles[key] = TuLinhItemProfile(rules=[StatRule(name="Ngoại Công")], min_matched_rules=1)
        tab = self.tab = object.__new__(TuLinhTab)
        tab.config, tab.root, tab._log, tab._running, tab._click_count = cfg, Mock(), Mock(), True, 0
        tab.root.after.side_effect = lambda _delay, callback, *args: callback(*args)
        tab._stop_event, tab._expected_mouse_pos, tab._last_bot_move_ts = threading.Event(), None, 0.0
        tab._pt = lambda p: tuple(p)
        tab._find_game_hwnd = lambda: 1
        tab._frida = self.reader(game)
        tab._snap_game = Mock(return_value=False)
        tab._cursorless_session = Mock(return_value=nullcontext())
        tab._cursorless = SimpleNamespace(hwnd=1)
        tab._wait_real_cursor_off_game = Mock(return_value=False)
        tab._press, tab._click, tab._right_click = game._press, game._click, game._right_click
        tab.stop_auto, tab._record_item_match, tab._update_preview = Mock(), Mock(), Mock()
        tab.var_active_item = tab.var_min_matched = tab.lbl_status = Mock()
        tab._refresh_profile_header = tab._refresh_rules_tree = Mock()
        self.reads = []

        def scan(_prof, do_hover=True, previous_key=None):
            point = tab._board().cell_point(*tab._piece)
            slot = int(game.under(point).control[5:])
            self.reads.append(slot)
            line = opts[slot].pop(0)
            if previous_key == line:
                raise ValueError("vẫn đọc ra kết quả cũ")
            tab._last_frida_key = line
            return [line], DARK, 0.1
        tab._scan_item_tooltip = scan
        with patch("tu_linh_bang.open_memory", self.open_memory(game)), patch("tu_linh_tab.enable_thread_dpi_awareness"), \
                patch("tu_linh_tab.LegendBoard", lambda *a: board.LegendBoard(*a, memory=self.open_memory(game))), \
                patch("tu_linh_tab.cursor_state", return_value=(None, False)):
            (action or tab._auto_loop.__func__)(tab)
        return tab.stop_auto.call_args.args[0] if tab.stop_auto.called else ""

    def test_rolls_until_the_filter_passes_and_never_after(self):
        game = Game(results=[lambda g: g.change_opts(1)] * 5)
        reason = self.run_loop(game, {1: ["Lực Đạo +5", "Thể Phách +3", "Ngoại Công +20"]})
        self.assertEqual(reason, "")
        self.assertEqual(game.acts, [("phải", "Item_01"), "Btn_Confirm", "Btn_Confirm"])
        self.tab._record_item_match.assert_called_once()

    def test_item_that_already_passes_is_never_rolled_and_next_item_is_found(self):
        game = Game(results=[lambda g: g.change_opts(g.slot)])
        self.run_loop(game, {0: ["Ngoại Công +20"], 1: ["Ngoại Công +21"], 2: ["Lực Đạo +5", "Ngoại Công +9"],
                             3: ["Ngoại Công +22"]}, active="thanh_long", auto_next=True)
        self.assertEqual(game.acts, [("phải", "Item_00"), ("phải", "Item_01"), ("phải", "Item_02"), "Btn_Confirm",
                                     ("phải", "Item_03")])
        self.assertEqual(self.tab._record_item_match.call_count, 4)

    def test_unchanged_result_says_whether_the_game_sent_the_request(self):
        for results, dead, text in (([], set(), "ĐÃ gửi yêu cầu rèn"), ([], {"Btn_Confirm"}, "CHƯA gửi yêu cầu rèn")):
            game = Game(results=results)
            game.dead = dead
            reason = self.run_loop(game, {1: ["Lực Đạo +5", "Lực Đạo +5"]})
            self.assertRegex(reason, f"kết quả cũ.*Chuột ảo của tool đã bấm Rèn lại.*{text}")
            self.assertEqual(game.acts.count("Btn_Confirm"), 1)

    def test_swapped_item_or_closed_board_stops_before_the_next_roll(self):
        def swap(g): g.change_opts(1), g.put(0)
        def close(g): g.change_opts(1), setattr(g, "forge", False)
        for result, text in ((swap, "món khác"), (close, "đã đóng")):
            game = Game(results=[result])
            self.assertRegex(self.run_loop(game, {1: ["Lực Đạo +5", "Thể Phách +3"]}), text)
            self.assertEqual(game.acts.count("Btn_Confirm"), 1)

    def test_missing_item_stops_without_any_click(self):
        game = Game(["Thanh Long Giới Chỉ"])
        self.assertRegex(self.run_loop(game, {}), "Không thấy Bạch Hổ")
        self.assertEqual(game.acts, [])

    def test_test_click_rolls_once_and_never_a_passing_item(self):
        with patch.object(TuLinhTab, "sync_ui_to_config"), patch.object(TuLinhTab, "_run_test", lambda _s, _label, body: body()):
            for line, clicks in (("Ngoại Công +20", 0), ("Lực Đạo +5", 1)):
                game = Game(results=[lambda g: g.change_opts(1)])
                self.run_loop(game, {1: [line]}, action=lambda tab: tab._test_click())
                self.assertEqual(game.acts.count("Btn_Confirm"), clicks)
            text = " ".join(str(call) for call in self.tab._log.call_args_list)
            self.assertIn("đã rèn lại 1 lần", text)


if __name__ == "__main__":
    unittest.main()
