import socket
import unittest
from unittest.mock import patch

import requests

from entry_probe import _measure, _page
from jm_source import HttpClient, JmError, connection_error


class ProbeErrorsTest(unittest.TestCase):
    def test_probe_and_reader_use_system_proxy_when_override_is_blank(self):
        client = HttpClient("source.test")
        response = requests.Response()
        response.status_code = 200
        response._content = b"<html></html>"
        response._content_consumed = True
        proxies = {"https": "http://system-proxy.test:8080"}
        with patch("requests.sessions.get_environ_proxies", return_value=proxies), patch.object(
            requests.sessions.Session, "send", return_value=response
        ) as send:
            _page(client, "/albums")
            client.request("/albums")
        self.assertEqual(len(send.call_args_list), 2)
        for call in send.call_args_list:
            self.assertEqual(call.kwargs["proxies"]["https"], proxies["https"])

    def test_explicit_and_direct_routes_ignore_system_proxy(self):
        client = HttpClient("source.test", "http://custom-proxy.test:8080")
        self.assertFalse(client._session().trust_env)
        self.assertEqual(client._session().proxies["https"], client.proxy)
        direct = client._session(direct=True)
        self.assertFalse(direct.trust_env)
        self.assertEqual(direct.proxies, {})

    def test_dns_failure_names_the_failed_host_after_a_redirect(self):
        client = HttpClient("source.test")
        def fail(*args, **kwargs):
            try:
                raise socket.gaierror("name lookup failed")
            except socket.gaierror as cause:
                request = requests.Request("GET", "https://redirect.test/albums").prepare()
                raise requests.ConnectionError("lookup", request=request) from cause
        with patch.object(client._session(direct=True), "get", side_effect=fail):
            with self.assertRaises(JmError) as error:
                client._try_once("https://source.test/albums", direct=True)
        self.assertEqual(error.exception.kind, "dns")
        self.assertIn("redirect.test", error.exception.message)

    def test_timeout_stays_distinct_from_invalid_image_and_success(self):
        self.assertEqual(connection_error(requests.ReadTimeout(), "https://source.test").kind, "timeout")
        choice = {"value":"1","label":"分流一"}
        def bad_image(_):
            raise ValueError("图源没有返回有效图片")
        failure = _measure(choice, bad_image)
        self.assertIsNone(failure["ms"])
        self.assertEqual(failure["kind"], "parse")
        self.assertEqual(failure["error"], "图源没有返回有效图片")
        self.assertGreaterEqual(_measure(choice, lambda _: None)["ms"], 1)

