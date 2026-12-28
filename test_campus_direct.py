"""Offline tests. No browser, network requests or real profiles."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import campus_direct as direct


class DirectScopeTest(unittest.TestCase):
    def test_host_and_port(self):
        net = direct.Physical(1, "192.0.2.1", ["192.0.2.2"])
        with patch.object(net, "addresses", side_effect=AssertionError):
            for domain in ["badjnu.edu.cn", "jnu.edu.cn.example.org", "foo..jnu.edu.cn",
                           "localhost", "127.0.0.1", "x/jnu.edu.cn", "-x.jnu.edu.cn"]:
                self.assertFalse(direct.permitted(domain))
                with self.assertRaises(ValueError):
                    net.connect(domain, 443)
            with self.assertRaises(ValueError):
                net.connect("auth4.jnu.edu.cn", 22)
        self.assertTrue(direct.permitted("AUTH4.jnu.edu.cn."))
        self.assertTrue(direct.permitted("jnu.edu.cn"))

    def test_deny_unrelated_connect_and_pac(self):
        for path in ["CONNECT example.org:443", "CONNECT jnu.edu.cn:2222", "GET /fake.pac"]:
            handler = direct.Handler.__new__(direct.Handler)
            handler.server, handler.request = Mock(), Mock()
            handler.request.recv.return_value = (path[1:] + " HTTP/1.1\r\n\r\n").encode()
            handler.http(path[:1].encode())
            self.assertTrue(handler.request.sendall.call_args.args[0].startswith(b"HTTP/1.1 403"))
            handler.server.net.connect.assert_not_called()


class DirectLifecycleTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.root = Path(scratch.name)
        self.addCleanup(scratch.cleanup)
        self.enter_patch("data_dir", return_value=self.root)
        self.network = self.enter_patch("network", return_value=Mock(count=0))
        self.servers = self.enter_patch("CampusServer", side_effect=self.fake_server)
        self.addCleanup(direct.shutdown)

    def enter_patch(self, name, **kwargs):
        m = patch.object(direct, name, **kwargs)
        self.addCleanup(m.stop)
        return m.start()

    @staticmethod
    def fake_server(net, port=0, token=None):
        port = port or 54321
        token = token or "a" * 40
        url = f"http://127.0.0.1:{port}/{token}/jnu.pac"
        return Mock(net=net, port=port, token=token, url=url, pac_reads=0)

    def test_once_status_and_restart(self):
        self.assertFalse(any(direct.status().values()))
        self.assertIsNone(direct.proxy_for("https://jwxk.jnu.edu.cn/"))
        with ThreadPoolExecutor(4) as pool:
            urls = set(pool.map(lambda _: direct.ensure_started(), range(8)))
        self.assertEqual(len(urls), 1)
        self.network.assert_called_once()
        self.assertEqual(direct.status(), {
            "direct_ready": True, "direct_used": False, "direct_pac": False,
        })
        direct._server.net.count = direct._server.pac_reads = 1
        self.assertTrue(all(direct.status().values()))
        self.assertEqual(direct.proxy_for("https://JWXK.jnu.edu.cn:443/"), "http://127.0.0.1:54321")
        for bad in ["http://jnu.edu.cn", "https://example.org", "https://jnu.edu.cn:123",
                    "https://jnu.edu.cn@evil.org/", "https://evil.org@jnu.edu.cn",
                    "https://jnu.edu.cn:abc", "https://[::1", "https://localhost"]:
            self.assertIsNone(direct.proxy_for(bad))
        direct.shutdown()
        self.assertFalse(any(direct.status().values()))
        self.assertIn(direct.ensure_started(), urls)
        self.assertEqual(self.servers.call_args.args[1:], (54321, "a" * 40))

    def test_recover_busy_port(self):
        state = self.root / ".campus_route.json"
        state.write_text(json.dumps({"port": 56789, "token": "e"*40}))
        self.servers.side_effect = [OSError("busy"), self.fake_server(self.network.return_value)]
        self.assertIn(":54321/", direct.ensure_started())
        self.assertEqual(json.loads(state.read_text())["port"], 54321)

    def test_ignore_bad_state(self):
        state = self.root / ".campus_route.json"
        state.write_text(json.dumps({"port": 12345, "token": "bad/path"}))
        direct.ensure_started()
        self.assertEqual(self.servers.call_args.args[1:], (0, None))

    def test_failure_can_retry(self):
        self.network.side_effect = OSError("offline")
        with self.assertRaises(RuntimeError):
            direct.ensure_started()
        self.assertFalse(any(direct.status().values()))
        self.network.side_effect = None
        self.assertTrue(direct.ensure_started())
