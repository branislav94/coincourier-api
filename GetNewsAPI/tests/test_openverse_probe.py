from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import unittest
from unittest.mock import Mock, patch

import openverse_probe as probe


def response(status=200, payload=None, *, headers=None):
    result = Mock(status_code=status, headers=headers or {"Content-Type": "application/json"})
    result.json.return_value = payload if payload is not None else {"results": []}
    return result


class OpenverseProbeTests(unittest.TestCase):
    def test_authenticated_search_uses_only_the_fresh_grant(self) -> None:
        '''Exercise the deployed form and Bearer sequence without persistent cache or a token override.'''
        session = Mock()
        session.request.side_effect = [response(payload={'access_token': 'fresh-private-grant'}), response()]
        with (
            patch.object(probe.requests, 'Session', return_value=session),
            patch('image_search.cache.Path.write_text') as write,
            redirect_stdout(io.StringIO()) as output,
        ):
            status = probe.main(['--mode', 'authenticated', '--identify', '--query', 'ethereum'])
        self.assertEqual(status, 0)
        post, get = session.request.call_args_list
        self.assertEqual(post.args, ('POST', probe.OFFICIAL_TOKEN_URL))
        self.assertEqual(post.kwargs['data']['grant_type'], 'client_credentials')
        self.assertEqual(get.args, ('GET', probe.OFFICIAL_API_BASE_URL + 'images/'))
        self.assertEqual(get.kwargs['headers']['Authorization'], 'Bearer fresh-private-grant')
        self.assertEqual(get.kwargs['params']['page_size'], 1)
        self.assertEqual(get.kwargs['params']['q'], 'ethereum')
        self.assertFalse(post.kwargs['allow_redirects'] or get.kwargs['allow_redirects'])
        record = json.loads(output.getvalue())
        self.assertEqual((record['oauth_status'], record['http_status'], record['phase']), (200, 200, 'search'))
        self.assertTrue(record['token_received'])
        self.assertNotIn('private', output.getvalue())
        write.assert_not_called()

    def test_authenticated_challenge_stops_before_search(self) -> None:
        '''Replay the production challenge without storing a Ray value, credentials or HTML.'''
        session = Mock()
        challenge = response(403, headers={
            'Content-Type': 'text/html', 'Server': 'cloudflare', 'CF-Ray': 'private-ray',
            'cf-mitigated': 'challenge', 'Set-Cookie': 'private-cookie',
        })
        session.request.return_value = challenge
        record, = probe.run_probes(path='direct', mode='authenticated', session=session, identify=True)
        self.assertEqual(session.request.call_count, 1)
        challenge.json.assert_not_called()
        self.assertEqual((record['phase'], record['reason']), ('oauth', 'edge_access_denied'))
        self.assertTrue(record['cf_challenge'])
        self.assertFalse(record['token_received'])
        self.assertNotIn('private', json.dumps(record))

    def test_authenticated_error_is_bound_to_the_correct_phase(self) -> None:
        '''Failed search transport cannot inherit HTTP success, trigger refresh or leak exception text.'''
        for failure, expected in ((response(401), 401), (RuntimeError('private reason'), None)):
            with self.subTest(expected=expected):
                session = Mock()
                session.request.side_effect = [response(payload={'access_token': 'private-grant'}), failure]
                record, = probe.run_probes(path='direct', mode='authenticated', session=session)
                self.assertEqual(session.request.call_count, 2)
                self.assertEqual((record['phase'], record['outcome']), ('search', 'failed'))
                self.assertEqual(record['oauth_status'], 200)
                self.assertEqual(record.get('http_status'), expected)
                self.assertNotIn('private', json.dumps(record))

    def test_missing_or_incomplete_credentials_never_trigger_search(self) -> None:
        '''Do not report unauthenticated traffic as a credential check.'''
        for client_id in ('', 'private-client-id', '  '):
            session = Mock()
            with patch.multiple(probe, OPENVERSE_CLIENT_ID=client_id, OPENVERSE_CLIENT_SECRET=''):
                record, = probe.run_probes(path='direct', mode='authenticated', session=session)
            self.assertIn(record['outcome'], ('skipped', 'failed'))
            session.request.assert_not_called()

    def setUp(self):
        settings = patch.multiple(
            probe, OPENVERSE_API_BASE_URL="https://relay.example/v1/",
            OPENVERSE_TOKEN_URL="https://relay.example/v1/auth_tokens/token/",
            OPENVERSE_HTTPS_PROXY="http://approved-proxy.example:8080",
            OPENVERSE_ACCESS_TOKEN="temporary-secret-token",
            OPENVERSE_CLIENT_ID="private-client-id", OPENVERSE_CLIENT_SECRET="private-client-secret",
        )
        settings.start()
        self.addCleanup(settings.stop)

    def test_direct_anonymous_ignores_configured_routes_and_credentials(self):
        session = Mock()
        session.request.return_value = response()
        records = probe.run_probes(path="direct", mode="anonymous", session=session)
        args, kwargs = session.request.call_args
        self.assertEqual(args, ("GET", "https://api.openverse.org/v1/images/"))
        self.assertEqual(kwargs["proxies"], {"http": "", "https": "", "all": ""})
        self.assertEqual(kwargs["headers"], {})
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(records[0]["outcome"], "ok")
        self.assertEqual(records[0]["http_status"], 200)

    def test_configured_path_uses_explicit_approved_proxy_and_endpoint(self):
        session = Mock()
        session.request.return_value = response()
        record = probe.run_probes(path="configured", mode="anonymous", session=session)[0]
        self.assertEqual(session.request.call_args.args[1], "https://relay.example/v1/images/")
        self.assertEqual(session.request.call_args.kwargs["proxies"]["https"], "http://approved-proxy.example:8080")
        self.assertEqual(record["outcome"], "ok")

    def test_identification_uses_one_truthful_header_pair_for_oauth_and_search(self):
        session = Mock()
        session.request.side_effect = [
            response(payload={"access_token": "returned-secret-token"}), response(), response(),
        ]
        records = probe.run_probes(path="direct", mode="all", session=session, identify=True)
        self.assertEqual(session.request.call_count, 3)
        expected = probe.IDENTIFICATION_HEADERS
        self.assertEqual(expected["Accept"], "application/json")
        self.assertTrue(expected["User-Agent"].startswith("CoinCourierGetNewsAPI/"))
        self.assertIn("https://github.com/branislav94/coincourier-api", expected["User-Agent"])
        for browser in ("Mozilla", "Chrome", "Firefox", "Safari"):
            self.assertNotIn(browser, expected["User-Agent"])
        for call in session.request.call_args_list:
            headers = call.kwargs["headers"]
            self.assertEqual({key: headers[key] for key in expected}, expected)
            self.assertNotIn("Content-Type", headers)
            self.assertFalse(call.kwargs["allow_redirects"])
        oauth, anonymous, bearer = session.request.call_args_list
        self.assertEqual(oauth.args, ("POST", probe.OFFICIAL_TOKEN_URL))
        self.assertEqual(anonymous.args, ("GET", probe.OFFICIAL_API_BASE_URL + "images/"))
        self.assertNotIn("Authorization", oauth.kwargs["headers"])
        self.assertNotIn("Authorization", anonymous.kwargs["headers"])
        self.assertEqual(set(oauth.kwargs["headers"]), set(expected))
        self.assertEqual(set(anonymous.kwargs["headers"]), set(expected))
        self.assertEqual(set(bearer.kwargs["headers"]), set(expected) | {"Authorization"})
        self.assertEqual(bearer.kwargs["headers"]["Authorization"], "Bearer temporary-secret-token")
        self.assertTrue(all(record["request_identification"] == "product" for record in records))

    def test_identification_preserves_custom_route_and_does_not_mutate_session(self):
        session = Mock()
        session.headers = {"User-Agent": "existing-client"}
        session.proxies = {"https": "http://existing-proxy.example"}
        session.request.return_value = response()
        records = probe.run_probes(path="both", mode="anonymous", session=session, identify=True)
        direct, configured = session.request.call_args_list
        self.assertEqual(direct.args[1], probe.OFFICIAL_API_BASE_URL + "images/")
        self.assertEqual(direct.kwargs["proxies"], {"http": "", "https": "", "all": ""})
        self.assertEqual(configured.args[1], "https://relay.example/v1/images/")
        self.assertEqual(configured.kwargs["proxies"]["https"], "http://approved-proxy.example:8080")
        self.assertEqual(direct.kwargs["headers"], configured.kwargs["headers"])
        self.assertEqual(session.headers, {"User-Agent": "existing-client"})
        self.assertEqual(session.proxies, {"https": "http://existing-proxy.example"})
        self.assertEqual([record["outcome"] for record in records], ["ok", "ok"])

    def test_identified_bearer_cli_keeps_token_out_of_output_and_cache(self):
        session = Mock()
        session.request.return_value = response()
        with (
            patch.object(probe.requests, "Session", return_value=session),
            patch("image_search.cache.Path.write_text") as write,
            redirect_stdout(io.StringIO()) as output,
        ):
            status = probe.main(["--path", "direct", "--mode", "bearer", "--identify"])
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(output.getvalue())["request_identification"], "product")
        headers = session.request.call_args.kwargs["headers"]
        self.assertEqual(headers["Authorization"], "Bearer temporary-secret-token")
        self.assertEqual(headers["Accept"], "application/json")
        for secret in ("temporary-secret-token", "private-client-id", "private-client-secret"):
            self.assertNotIn(secret, output.getvalue())
        write.assert_not_called()

    def test_identification_keeps_json_auth_failures_distinct_from_html_edge_denial(self):
        cases = (
            (401, "application/json", "authentication_failed"),
            (403, "application/json", "authentication_failed"),
            (403, "text/html", "edge_access_denied"),
        )
        for status, content_type, expected in cases:
            with self.subTest(status=status, content_type=content_type):
                session = Mock()
                result = response(status, {"detail": "private-response"}, headers={
                    "Content-Type": content_type, "Server": "cloudflare", "CF-Ray": "private-ray",
                })
                result.text = "private-html-body"
                session.request.return_value = result
                record = probe.run_probes(path="direct", mode="oauth", session=session, identify=True)[0]
                self.assertEqual(record["reason"], expected)
                self.assertEqual(record["http_status"], status)
                self.assertEqual(record["content_type"], content_type)
                self.assertNotIn("private", json.dumps(record))
                result.json.assert_not_called()

    def test_oauth_reports_presence_without_returning_or_printing_token(self):
        session = Mock()
        session.request.return_value = response(payload={"access_token": "returned-secret-token"})
        with patch.object(probe.requests, "Session", return_value=session), redirect_stdout(io.StringIO()) as output:
            status = probe.main(["--path", "direct", "--mode", "oauth"])
        self.assertEqual(status, 0)
        self.assertTrue(json.loads(output.getvalue())["token_received"])
        self.assertEqual(session.request.call_args.args[0], "POST")
        for secret in ("private-client-id", "private-client-secret", "temporary-secret-token", "returned-secret-token"):
            self.assertNotIn(secret, output.getvalue())

    def test_bearer_probe_skips_oauth_and_never_caches(self):
        session = Mock()
        session.request.return_value = response()
        with patch("image_search.cache.Path.write_text") as cache_write, patch("image_search.cache.Path.mkdir") as mkdir:
            records = probe.run_probes(path="configured", mode="bearer", session=session)
        self.assertEqual(session.request.call_count, 1)
        self.assertEqual(session.request.call_args.args[0], "GET")
        self.assertEqual(session.request.call_args.kwargs["headers"], {"Authorization": "Bearer temporary-secret-token"})
        self.assertNotIn("temporary-secret-token", json.dumps(records))
        cache_write.assert_not_called()
        mkdir.assert_not_called()

    def test_missing_credentials_or_bearer_are_explicit_skips(self):
        session = Mock()
        session.request.return_value = response()
        with patch.multiple(probe, OPENVERSE_CLIENT_ID="", OPENVERSE_CLIENT_SECRET="", OPENVERSE_ACCESS_TOKEN=""):
            records = probe.run_probes(path="direct", mode="all", session=session)
        # Only anonymous search is attempted; supply its fixture explicitly.
        self.assertEqual(records[0]["reason"], "missing_credentials")
        self.assertEqual(records[-1]["reason"], "missing_access_token")
        self.assertEqual(session.request.call_count, 1)
        self.assertEqual(records[1]["outcome"], "ok")

    def test_invalid_cli_arguments_never_echo_a_supplied_secret(self):
        with redirect_stderr(io.StringIO()) as output, self.assertRaises(SystemExit) as stopped:
            probe.main(["--access-token", "accidental-secret-token"])
        self.assertEqual(stopped.exception.code, 2)
        self.assertNotIn("accidental-secret-token", output.getvalue())

    def test_edge_diagnostics_exclude_html_cookies_ray_value_and_secrets(self):
        session = Mock()
        result = response(403, headers={
            "Content-Type": "text/html; charset=UTF-8", "Server": "cloudflare",
            "CF-Ray": "private-ray-value", "Set-Cookie": "private-cookie",
        })
        result.json.side_effect = AssertionError("HTML must not be decoded")
        result.text = "<html>private-body private-client-id</html>"
        session.request.return_value = result
        records = probe.run_probes(path="direct", mode="oauth", session=session)
        self.assertEqual(records[0]["reason"], "edge_access_denied")
        self.assertTrue(records[0]["server_cloudflare"])
        self.assertTrue(records[0]["cf_ray_present"])
        result.json.assert_not_called()
        for forbidden in ("private-ray-value", "private-cookie", "private-body", "private-client-id", "private-client-secret"):
            self.assertNotIn(forbidden, json.dumps(records))

    def test_json_401_remains_authentication_failure(self):
        session = Mock()
        session.request.return_value = response(401, payload={"detail": "private response"})
        record = probe.run_probes(path="direct", mode="oauth", session=session)[0]
        self.assertEqual(record["reason"], "authentication_failed")
        self.assertEqual(record["http_status"], 401)
        self.assertNotIn("private", json.dumps(record))

    def test_invalid_configuration_and_transport_messages_are_not_exposed(self):
        session = Mock()
        with patch.object(probe, "OPENVERSE_HTTPS_PROXY", "https://private-user:private-password@proxy.example"):
            records = probe.run_probes(path="configured", mode="anonymous", session=session)
        self.assertEqual(records[0]["reason"], "invalid_configuration")
        session.request.assert_not_called()
        session.request.side_effect = RuntimeError("private transport details")
        records = probe.run_probes(path="direct", mode="anonymous", session=session)
        self.assertNotIn("private", json.dumps(records))


if __name__ == "__main__":
    unittest.main()
