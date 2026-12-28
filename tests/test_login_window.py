"""Dedicated browser discovery using temporary markers and mocked loopback responses."""
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import jnu_auth as auth


class LoginWindowTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(auth, "__file__", str(self.root / "jnu_auth.py")))
        self.browser = self.enterContext(patch.object(auth, "find_browser_executable", return_value="msedge.exe"))
        self.launch = self.enterContext(patch.object(auth.subprocess, "Popen"))
        self.sleep = self.enterContext(patch.object(auth.time, "sleep"))
        self.get = self.enterContext(patch.object(auth._LOCAL_SESSION, "get"))
        self.profile = self.root / ".browser_profile_edge"
        self.marker = self.profile / "DevToolsActivePort"
        self.endpoint = "/devtools/browser/45bcda78-f883-4914-ae1a-5c281be9cc7b"
        self.local = "ws://127.0.0.1:40123" + self.endpoint
        self.get.return_value.status_code = 200
        self.get.return_value.json.return_value = {"webSocketDebuggerUrl": self.local}

    def write_marker(self, contents=None):
        self.profile.mkdir(exist_ok=True)
        if contents is None:
            contents = f"40123\r\n{self.endpoint}\r\n"
        self.marker.write_bytes(contents.encode("ascii"))

    def test_only_selected_dedicated_profile_counts(self):
        self.assertEqual(auth.login_profile(), self.profile)
        self.assertFalse(auth.has_login_profile())
        (self.root / ".ui_app_profile" / "Default").mkdir(parents=True)
        self.profile.mkdir()
        self.assertFalse(auth.has_login_profile())
        (self.profile / "Default").mkdir()
        self.assertTrue(auth.has_login_profile())
        self.write_marker()
        self.browser.return_value = "chrome.exe"
        self.assertEqual(auth.login_profile(), self.root / ".browser_profile")
        self.assertFalse(auth.has_login_profile())
        self.assertIsNone(auth.existing_login_port())
        self.browser.return_value = None
        self.assertIsNone(auth.login_profile())
        self.assertIsNone(auth.open_login_window())
        self.get.assert_not_called()
        self.launch.assert_not_called()

    def test_incomplete_or_malformed_marker_never_probes_other_ports(self):
        self.assertIsNone(auth.existing_login_port())
        for content in ("", "40123", "80\n"+self.endpoint, "65536\n"+self.endpoint,
                        "40123\n/devtools/page/test", "40123\n"+self.endpoint+"?key",
                        "40123\nhttps://example.invalid/", "40123\n"+self.endpoint+"\nthird",
                        "40123\n/devtools/browser/"+"x"*520):
            with self.subTest(content=content[:20]):
                self.write_marker(content)
                self.assertIsNone(auth.existing_login_port())
        self.get.assert_not_called()

    def test_reuse_requires_exact_port_and_instance(self):
        self.write_marker()
        for value in ([], {}, {"webSocketDebuggerUrl": self.local.replace("40123", "40124")},
                      {"webSocketDebuggerUrl": self.local.replace("127.0.0.1", "example.invalid")},
                      {"webSocketDebuggerUrl": self.local+"x"}):
            with self.subTest(value=value):
                self.get.return_value.json.return_value = value
                self.assertIsNone(auth.existing_login_port())
        self.get.return_value.status_code = 302
        self.get.return_value.json.return_value = {"webSocketDebuggerUrl": self.local}
        self.assertIsNone(auth.existing_login_port())
        self.get.return_value.status_code = 200
        self.get.return_value.json.side_effect = ValueError()
        self.assertIsNone(auth.existing_login_port())
        self.get.side_effect = auth.requests.Timeout()
        self.assertIsNone(auth.existing_login_port())

    def test_active_window_is_reused_without_opening_another_tab(self):
        self.write_marker()
        tab = {"type": "page", "url": "https://jwxk.jnu.edu.cn/"}
        with patch.object(auth, "list_cdp_tabs", return_value=("local", [tab])):
            self.assertEqual(auth.open_login_window(), 40123)
        self.launch.assert_not_called()
        self.sleep.assert_not_called()

    def test_reopen_missing_school_tab_once_in_live_browser(self):
        self.write_marker()
        other = {"type": "page", "url": "edge://newtab/"}
        for tabs in ([], [other]):
            with self.subTest(tabs=tabs), patch.object(auth, "list_cdp_tabs", return_value=("local", tabs)):
                self.launch.reset_mock()
                self.assertEqual(auth.open_login_window(), 40123)
                self.launch.assert_called_once()
                args = self.launch.call_args.args[0]
                self.assertEqual(args[-1], auth.JWXK_HOME)
                self.assertIn("--user-data-dir="+str(self.profile), args)

    def test_do_not_add_tab_on_failed_listing_or_during_redirect(self):
        self.write_marker()
        school = {"type": "page", "url": "https://icas.jnu.edu.cn/cas/login"}
        for sequence in ([(None, [])], [("local", []), ("local", [school])],
                         [("local", [school, school])]):
            with self.subTest(sequence=sequence), patch.object(auth, "list_cdp_tabs", side_effect=sequence):
                auth.open_login_window()
                self.launch.assert_not_called()

    def test_error_is_not_evidence_of_empty_window(self):
        self.get.return_value.status_code = 500
        self.get.return_value.json.return_value = []
        with patch.object(auth, "cdp_base_url", return_value="http://127.0.0.1:40123"):
            self.assertEqual(auth.list_cdp_tabs(40123), (None, []))

    def test_waits_for_new_browser_marker(self):
        def pending(_):
            if self.sleep.call_count == 2:
                self.write_marker()
        self.sleep.side_effect = pending
        self.assertEqual(auth.open_login_window(), 40123)
        self.launch.assert_called_once()
        args = self.launch.call_args.args[0]
        self.assertEqual(args[0], "msedge.exe")
        self.assertIn("--remote-debugging-port=0", args)
        self.assertIn("--user-data-dir="+str(self.profile), args)
        self.assertEqual(args[-1], auth.JWXK_HOME)
        self.assertEqual(self.sleep.call_count, 2)
        self.assertEqual(self.get.call_count, 1)

    def test_packaged_direct_login_reuses_only_matching_browser_and_route(self):
        pac = "http://127.0.0.1:49921/test/jnu.pac"
        self.enterContext(patch.object(auth, "direct_enabled", return_value=True))
        route = self.enterContext(patch.object(auth.campus_direct, "ensure_started", return_value=pac))
        self.sleep.side_effect = lambda _: self.write_marker()
        self.assertEqual(auth.open_login_window(), 40123)
        args = self.launch.call_args.args[0]
        self.assertIn("--proxy-pac-url="+pac, args)
        self.assertIn("--user-data-dir="+str(self.profile), args)
        self.assertEqual(args[-1], auth.JWXK_HOME)
        with patch.object(auth, "school_window_state", return_value="present"):
            self.assertEqual(auth.open_login_window(), 40123)
            route.return_value = pac + ".new"
            with self.assertRaisesRegex(RuntimeError, "旧学校窗口"):
                auth.open_login_window()
        self.launch.assert_called_once()

    def test_old_browser_cannot_silently_bypass_direct_login(self):
        self.write_marker()
        self.enterContext(patch.object(auth, "direct_enabled", return_value=True))
        self.enterContext(patch.object(auth.campus_direct, "ensure_started", return_value="http://127.0.0.1:44123/test"))
        with self.assertRaisesRegex(RuntimeError, "旧学校窗口"):
            auth.open_login_window()
        self.launch.assert_not_called()

    def test_validation_uses_loopback_and_requires_matching_account(self):
        student = auth.AuthContext("fake", "fake", student_code="S1")
        proxy = "http://127.0.0.1:49921"
        self.enterContext(patch.object(auth.campus_direct, "proxy_for", return_value=proxy))
        get = self.enterContext(patch.object(auth.requests, "get"))
        get.return_value.status_code = 200
        get.return_value.text = "{}"
        get.return_value.json.return_value = {"code": 1, "data": {"code": "S2", "campus": "1"}}
        self.assertIsNone(auth.verify_and_fetch_student(student))
        self.assertEqual(get.call_args.kwargs["proxies"], {"https": proxy})
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        self.assertTrue(get.call_args.kwargs.get("verify", True))
        get.return_value.json.return_value["data"]["code"] = "S1"
        self.assertTrue(auth.verify_and_fetch_student(student))

    def test_no_marker_and_launch_failure_do_not_fall_back_to_default_port(self):
        self.assertIsNone(auth.open_login_window())
        self.launch.assert_called_once()
        self.launch.side_effect = OSError()
        self.assertIsNone(auth.open_login_window())
        self.get.assert_not_called()

    def test_directory_links_never_redirect_discovery(self):
        self.write_marker()
        (self.profile / "Default").mkdir()
        for target in (self.profile, self.profile / "Default", self.marker):
            with self.subTest(target=target), patch.object(auth, "_linked", side_effect=lambda p: p == target):
                self.assertIsNone(auth.existing_login_port())
                self.assertIsNone(auth.open_login_window())
        self.get.assert_not_called()
        self.launch.assert_not_called()

    def test_custom_legacy_arguments_are_not_silently_overridden(self):
        self.assertFalse(auth.launch_debug_browser(0, profile_dir=str(self.root)))
        self.assertFalse(auth.launch_debug_browser(0, url="about:blank"))
        self.get.assert_not_called()
        self.launch.assert_not_called()
