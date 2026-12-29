"""Offline Scintilla checks. All Win32 calls, including message delivery, are simulated."""

import ctypes as ct
import unittest
from dataclasses import replace
from unittest.mock import patch

from better_windows_mcp import scintilla as sci
from better_windows_mcp.desktop import Window
from better_windows_mcp.session import Blocked

EDITOR = 31
WINDOW = Window(11, 99, 7.5, "练习", (-400, 80, 0, 500), 144, EDITOR, 8192)


class ScintillaTests(unittest.TestCase):
    def setUp(self):
        self.gui = self.enterContext(patch.object(sci, "gui"))
        self.user = self.enterContext(patch.object(sci, "user32"))
        self.process = self.enterContext(patch.object(sci, "win32process"))
        self.sessions = self.enterContext(patch.object(sci, "win32ts"))
        self.level = self.enterContext(patch.object(sci, "integrity", return_value=8192))
        self.front = self.enterContext(patch.object(sci, "foreground", return_value=WINDOW))
        self.sessions.ProcessIdToSessionId.return_value = 3
        self.process.GetWindowThreadProcessId.return_value = (100, WINDOW.pid)
        self.children = [EDITOR, 32, 33]
        self.gui.EnumChildWindows.side_effect = lambda parent, callback, data: [
            callback(h, data) for h in self.children
        ]
        self.gui.GetClassName.side_effect = lambda h: "Static" if h == 33 else "Scintilla"
        self.gui.IsWindowVisible.side_effect = lambda h: h != 32
        self.gui.IsWindowEnabled.return_value = True
        self.gui.GetAncestor.return_value = WINDOW.hwnd
        self.gui.GetClientRect.return_value = (0, 0, 400, 450)
        self.gui.ClientToScreen.side_effect = lambda h, p: (p[0] - 420, p[1] + 90)
        self.gui.WindowFromPoint.return_value = EDITOR
        self.values = {
            2006: 160,  # length
            2008: 23,  # current byte
            2140: 1,  # read-only
            2152: 19,  # first displayed row, including wrapping
            2154: 15,  # logical lines
            2156: 4,  # left padding
            2158: 8,  # right padding
            2159: 0,  # unchanged
            2243: [32, 16],
            2253: 2,
            2374: -2,  # signed zoom
            2381: 1,  # focused
        }
        self.send = self.user.SendMessageTimeoutW
        self.send.side_effect = self.respond

    def respond(self, hwnd, msg, index, param, flags, timeout, out):
        value = self.values[msg]
        if isinstance(value, list):
            value = value[index.value]
        if callable(value):
            value = value()
        ct.cast(out, ct.POINTER(ct.c_ssize_t))[0] = value
        return 1

    def test_only_timed_scalar_queries_and_center_excludes_line_number_gutter(self):
        view = sci.read_view(WINDOW)
        self.assertEqual(
            view,
            sci.ScintillaView(
                EDITOR, (-400, 90, -20, 500), (-198, 295), 19, 15, 23, True, False, -2, 160
            ),
        )
        self.assertGreaterEqual(self.gui.WindowFromPoint.call_count, 2)
        for args, _ in self.send.call_args_list:
            hwnd, msg, index, param, flags, timeout, _ = args
            self.assertEqual(hwnd.value, EDITOR)
            self.assertIn(msg, self.values)
            self.assertIn(index.value, (0, 1) if msg == 2243 else (0,))
            self.assertEqual(param.value, 0)
            self.assertTrue(flags & 2)  # SMTO_ABORTIFHUNG
            self.assertTrue(0 < timeout <= 100)

    def test_zero_reply_is_valid_for_unmodified_empty_document(self):
        self.values.update({2006: 0, 2008: 0, 2152: 0, 2154: 1, 2253: 0, 2374: 0})
        view = sci.read_view(WINDOW)
        self.assertEqual((view.length, view.lines, view.position, view.top), (0, 1, 0, 0))
        self.assertFalse(view.modified)

    def test_untrusted_session_or_integrity_does_not_query_child(self):
        for source, target in [(None, 8192), (8192, 12288), (12288, None)]:
            self.level.return_value = source
            with self.subTest(source=source, target=target), self.assertRaises(Blocked):
                sci.read_view(replace(WINDOW, level=target))
        self.sessions.ProcessIdToSessionId.side_effect = [3, 4]
        with self.assertRaises(Blocked):
            sci.read_view(WINDOW)
        self.send.assert_not_called()

    def test_wrong_process_or_ambiguous_or_disabled_child_never_queried(self):
        self.children = []
        with self.assertRaises(Blocked):
            sci.read_view(WINDOW)
        self.children = [EDITOR, 34]
        with self.assertRaises(Blocked):
            sci.read_view(WINDOW)
        self.children = [EDITOR]
        self.gui.IsWindowEnabled.return_value = False
        with self.assertRaises(Blocked):
            sci.read_view(WINDOW)
        self.gui.IsWindowEnabled.return_value = True
        self.gui.GetAncestor.return_value = 12
        with self.assertRaises(Blocked):
            sci.read_view(WINDOW)
        self.gui.GetAncestor.return_value = WINDOW.hwnd
        self.process.GetWindowThreadProcessId.return_value = (100, 1000)
        with self.assertRaises(Blocked):
            sci.read_view(WINDOW)
        self.send.assert_not_called()

    def test_focus_mismatch_and_foreground_change(self):
        self.front.return_value = replace(WINDOW, focus=33)
        with self.assertRaises(Blocked):
            sci.read_view(self.front.return_value)
        self.send.assert_not_called()
        self.front.return_value = WINDOW
        self.values[2381] = 0
        with self.assertRaises(Blocked):
            sci.read_view(WINDOW)
        self.values[2381] = 1
        self.front.side_effect = [WINDOW, WINDOW, replace(WINDOW, hwnd=12)]
        with self.assertRaises(Blocked):
            sci.read_view(WINDOW)

    def test_reject_occluded_or_clipped_editor(self):
        self.gui.WindowFromPoint.return_value = 34
        with self.assertRaises(Blocked):
            sci.read_view(WINDOW)
        self.gui.WindowFromPoint.return_value = EDITOR
        self.gui.GetClientRect.return_value = (0, 0, 51, 120)
        with self.assertRaises(Blocked):
            sci.read_view(WINDOW)

    def test_unstable_and_invalid_replies(self):
        for message, bad in [
            (2253, 1000),
            (2243, [-1, 16]),
            (2152, -1),
            (2154, 0),
            (2008, 170),
            (2140, 2),
            (2159, -1),
            (2152, iter([0, 3]).__next__),
        ]:
            with (
                self.subTest(message=message),
                patch.dict(self.values, {message: bad}),
                self.assertRaises(Blocked),
            ):
                sci.read_view(WINDOW)

    def test_timeout_or_provider_error_fails_closed_without_exposing_text(self):
        self.send.side_effect = None
        self.send.return_value = 0
        with self.assertRaises(Blocked):
            sci.read_view(WINDOW)
        self.send.assert_called_once()
        self.send.side_effect = OSError("sensitive UI text")
        with self.assertRaises(Blocked) as caught:
            sci.read_view(WINDOW)
        self.assertNotIn("sensitive", str(caught.exception))
