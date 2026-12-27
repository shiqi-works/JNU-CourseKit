"""Offline regression tests. No browser, public service or school session used."""
import os
import tempfile
from unittest import TestCase
from unittest.mock import patch

import jnu_auth
import login_network as network
import workbench_server as wb


def tab(host="auth4.jnu.edu.cn", title="502 Bad Gateway"):
    return dict(type="page", title=title, url="https://"+host+"/?test=fictional")


class LoginNetwork(TestCase):
    def test_edge_first_with_chrome_fallback(self):
        edge=next(p for p in jnu_auth.BROWSER_CANDIDATES if p.endswith("msedge.exe"))
        chrome=next(p for p in jnu_auth.BROWSER_CANDIDATES if "Google" in p)
        with patch.object(os.path,"isfile",side_effect={edge,chrome}.__contains__):
            self.assertEqual(jnu_auth.find_browser_executable(),edge)
        with patch.object(os.path,"isfile",side_effect={chrome}.__contains__):
            self.assertEqual(jnu_auth.find_browser_executable(),chrome)

    def test_login_profiles_are_separate(self):
        for exe,folder in [("msedge.exe",".browser_profile_edge"),("chrome.exe",".browser_profile")]:
            with self.subTest(exe=exe), patch.object(jnu_auth,"find_browser_executable",return_value=exe), \
                    patch.object(jnu_auth,"is_cdp_available",side_effect=[False,True]), \
                    patch.object(jnu_auth.time,"sleep"), patch.object(os,"makedirs") as mkdir, \
                    patch.object(jnu_auth.subprocess,"Popen") as popen:
                self.assertTrue(jnu_auth.launch_debug_browser(12345))
                directory=os.path.join(os.path.dirname(os.path.abspath(jnu_auth.__file__)),folder)
                mkdir.assert_called_once_with(directory,exist_ok=True)
                args=popen.call_args.args[0]
                self.assertEqual(args[0],exe)
                self.assertIn("--user-data-dir="+directory,args)

    def test_strict_host_and_error_title(self):
        for code in ["502","503","504"]:
            self.assertEqual(network.gateway_code([tab(title=code+" Error")]),code)
        self.assertEqual(network.gateway_code([tab(title="HTTP ERROR 502")]),"502")
        for t in [tab("auth4.jnu.edu.cn.invalid"),tab("example.org"),tab(title="统一身份认证"),tab(title="课程502"),
                  dict(tab(),type="worker"),dict(tab(),url="https://[invalid"),None]:
            self.assertEqual(network.gateway_code([t]),"")

    def test_ready_page_wins_over_stale_gateway(self):
        for host in ["jwxk.jnu.edu.cn","icas.jnu.edu.cn"]:
            self.assertEqual(network.gateway_code([tab(),tab(host,"Ready")]),"")

    def test_only_code_returned_and_no_new_network_request(self):
        mgr=wb.AuthManager()
        with patch.object(jnu_auth,"list_cdp_tabs",return_value=("local",[tab()])) as listing:
            self.assertEqual(mgr.gateway_code(),"")
            listing.assert_not_called()
            mgr.cdp_port=45555
            mgr.opened=True
            self.assertEqual(mgr.gateway_code(),"502")
            mgr.auth=mgr.student_data=object()
            self.assertEqual(mgr.gateway_code(),"")
            listing.assert_called_once_with(45555)

    def test_reuse_never_opens_another_tab(self):
        mgr=wb.AuthManager()
        mgr.cdp_port=45555
        mgr.opened=True
        with patch.object(jnu_auth,"existing_login_port",return_value=45555), \
                patch.object(jnu_auth,"list_cdp_tabs",return_value=("local",[tab()])), \
                patch.object(jnu_auth,"_start_browser") as launch:
            self.assertTrue(mgr.launch())
            launch.assert_not_called()
            self.assertEqual(mgr.cdp_port,45555)
            self.assertEqual(mgr.launch_message,"")

    def test_user_reopen_after_close(self):
        mgr=wb.AuthManager()
        mgr.cdp_port=45555
        mgr.opened=True
        with patch.object(jnu_auth,"existing_login_port",return_value=None), \
                patch.object(jnu_auth,"open_login_window",return_value=45678) as launch:
            self.assertTrue(mgr.launch())
            launch.assert_called_once_with()
            self.assertEqual(mgr.cdp_port,45678)
            self.assertEqual(mgr.launch_message,"")

    def test_no_resolver_or_certificate_changes(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(jnu_auth,"find_browser_executable",return_value="chrome"), \
                patch.object(jnu_auth,"is_cdp_available",side_effect=[False,True]), \
                patch.object(jnu_auth.time,"sleep"),patch.object(jnu_auth.subprocess,"Popen") as popen:
            self.assertTrue(jnu_auth.launch_debug_browser(12345,profile_dir=temp))
            args=popen.call_args.args[0]
            self.assertEqual(args[-1],"https://jwxk.jnu.edu.cn")
            for arg in args:
                self.assertNotRegex(arg,"host-resolver|ignore-certificate|disable-web-security|proxy-server|verifyID")

    def test_unrelated_sites_do_not_disclose_any_page_details(self):
        self.assertEqual(network.gateway_code([tab("other.jnu.edu.cn"),tab(title="502 hidden private value")]),"502")
        self.assertEqual(network.gateway_code([]),"")
