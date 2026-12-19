import unittest
from unittest.mock import call, patch

import win32con

import win_input as wi


class WeaponClickTests(unittest.TestCase):
    def test_weapon_uses_original_screen_to_client_and_message_order(self):
        for scale in (100, 125, 150):
            origin = (158 + round(8 * scale / 100), 68 + round(42 * scale / 100))
            target = (592, 542)
            client = (target[0] - origin[0], target[1] - origin[1])
            lp = 0x01B001AA if scale == 100 else (client[1] << 16) | client[0]
            with (
                self.subTest(scale=scale),
                patch.object(wi, "is_valid_window", return_value=True),
                patch.object(wi.win32gui, "ScreenToClient", return_value=client) as convert,
                patch.object(wi, "_message_client_point", side_effect=AssertionError),
                patch.object(wi.win32gui, "PostMessage") as post,
                patch.object(wi.time, "sleep") as wait,
            ):
                message = wi.weapon_background_click(42, *target)
                convert.assert_called_once_with(42, target)
                self.assertIn(f"lParam=0x{lp:08X}", message)
                self.assertEqual(post.call_args_list, [
                    call(42, win32con.WM_MOUSEMOVE, 0, lp),
                    call(42, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp),
                    call(42, win32con.WM_LBUTTONUP, 0, lp),
                ])
                self.assertEqual(wait.call_args_list, [call(0.015), call(0.035)])

    def test_bag_still_uses_logical_client(self):
        with (
            patch.object(wi, "is_valid_window", return_value=True),
            patch.object(wi, "_message_client_point", return_value=(282, 274)) as convert,
            patch.object(wi, "_post_left_click") as send,
        ):
            self.assertTrue(wi.background_click_screen_point(42, 592, 542))
            convert.assert_called_once_with(42, 592, 542)
            send.assert_called_once_with(42, 282, 274, 0.035)

    def test_quick_restore_yields_to_manual_movement(self):
        for actual in [(100, 200), (101, 200)]:
            with (
                self.subTest(actual=actual),
                patch.object(wi, "get_physical_cursor_pos", side_effect=[(1, 2), (1, 2), actual, actual]),
                patch.object(wi, "set_physical_cursor_pos", return_value=True) as move,
            ):
                with wi.temporary_cursor_position() as (position, check):
                    position(100, 200)
                    if actual == (100, 200):
                        check()
                    else:
                        with self.assertRaises(ValueError):
                            check()
                expected = [call(100, 200)]
                if actual == (100, 200):
                    expected.append(call(1, 2))
                self.assertEqual(move.call_args_list, expected)
