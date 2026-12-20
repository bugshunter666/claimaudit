import io
import json
import os
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import claimaudit  # noqa: E402


PAGE = "<html><head><title>Release notes</title></head><body>Version 0.1.0 shipped today.</body></html>"
SOFT_404 = "<html><head><title>Not found</title></head><body>This page does not exist.</body></html>"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body=b"", headers=None):
        self.send_response(code)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_HEAD(self):
        if self.path == "/ok":
            self._send(200)
        elif self.path == "/missing":
            self._send(404)
        elif self.path == "/redirect":
            self._send(302, headers={"Location": "/ok"})
        elif self.path == "/nohead":
            self._send(405)
        elif self.path == "/nohead-limited":
            self._send(405)
        elif self.path == "/limited":
            self._send(429)
        elif self.path == "/badrequest":
            self._send(400)
        else:
            self._send(404)

    def do_GET(self):
        if self.path == "/ok":
            self._send(200, PAGE.encode())
        elif self.path == "/nohead":
            self._send(200, PAGE.encode())
        elif self.path == "/nohead-limited":
            self._send(429)
        elif self.path == "/soft404":
            self._send(200, SOFT_404.encode())
        elif self.path == "/missing":
            self._send(404, b"gone")
        elif self.path == "/limited":
            self._send(429)
        elif self.path == "/badrequest":
            self._send(400, b"bad")
        else:
            self._send(404)


class RpcHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        request = json.loads(self.rfile.read(length).decode())
        method = request.get("method")
        params = request.get("params", [])
        if method == "eth_getCode":
            result = "0x6080604052" if params[0].lower() == "0x" + "11" * 20 else "0x"
        elif method == "eth_getTransactionReceipt":
            if params[0].lower() == "0x" + "22" * 32:
                result = {"status": "0x1", "blockNumber": "0x10"}
            elif params[0].lower() == "0x" + "33" * 32:
                result = {"status": "0x0", "blockNumber": "0x11"}
            else:
                result = None
        else:
            result = None
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def serve(handler):
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, "http://127.0.0.1:%d" % server.server_port


class ServerMixin(unittest.TestCase):
    handler = Handler

    @classmethod
    def setUpClass(cls):
        cls.server, cls.base = serve(cls.handler)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()


class ExtractTests(unittest.TestCase):
    def test_finds_link_and_strips_trailing_punctuation(self):
        claims = claimaudit.extract("See https://example.com/page.")
        self.assertEqual([(c.kind, c.value) for c in claims], [("link", "https://example.com/page")])

    def test_reads_an_expectation_after_the_link(self):
        claims = claimaudit.extract("Docs: https://example.com/page {expect: Release notes}")
        self.assertEqual(claims[0].value, "https://example.com/page")
        self.assertEqual(claims[0].expect, "Release notes")

    def test_link_without_expectation_has_none(self):
        claims = claimaudit.extract("Docs: https://example.com/page")
        self.assertIsNone(claims[0].expect)

    def test_finds_backticked_repo_path(self):
        claims = claimaudit.extract("The realm lives in `contracts/questpot.gno` today.")
        self.assertEqual([(c.kind, c.value) for c in claims], [("path", "contracts/questpot.gno")])

    def test_ignores_backticked_prose_and_commands(self):
        claims = claimaudit.extract("Run `the build first` and then `npm run dev`.")
        self.assertEqual(claims, [])

    def test_finds_address_and_transaction_hash(self):
        text = "Contract 0x1111111111111111111111111111111111111111 at tx 0x" + "22" * 32
        self.assertEqual([c.kind for c in claimaudit.extract(text)], ["tx", "address"])

    def test_deduplicates_repeated_claims(self):
        text = "https://example.com and https://example.com again"
        self.assertEqual(len(claimaudit.extract(text)), 1)

    def test_keeps_line_numbers(self):
        claims = claimaudit.extract("first line\nhttps://example.com")
        self.assertEqual(claims[0].line, 2)


class LinkTests(ServerMixin):
    def test_ok_without_expectation_says_content_was_not_checked(self):
        status, detail = claimaudit.check_link(self.base + "/ok", timeout=5)
        self.assertEqual(status, claimaudit.OK)
        self.assertIn("content not checked", detail)

    def test_expectation_matches_page_body(self):
        status, detail = claimaudit.check_link(self.base + "/ok", timeout=5, expect="release notes")
        self.assertEqual(status, claimaudit.OK)
        self.assertIn("content matched", detail)

    def test_200_with_wrong_content_is_a_failure(self):
        status, detail = claimaudit.check_link(
            self.base + "/soft404", timeout=5, expect="Release notes"
        )
        self.assertEqual(status, claimaudit.FAILED)
        self.assertIn("does not contain", detail)

    def test_missing_is_a_failure(self):
        status, detail = claimaudit.check_link(self.base + "/missing", timeout=5)
        self.assertEqual(status, claimaudit.FAILED)
        self.assertEqual(detail, "HTTP 404")

    def test_redirect_is_reported_with_the_final_url(self):
        status, detail = claimaudit.check_link(self.base + "/redirect", timeout=5)
        self.assertEqual(status, claimaudit.OK)
        self.assertIn("redirected to", detail)

    def test_head_refused_falls_back_to_get(self):
        status, _ = claimaudit.check_link(self.base + "/nohead", timeout=5)
        self.assertEqual(status, claimaudit.OK)

    def test_rate_limit_raises(self):
        with self.assertRaises(claimaudit.RateLimited):
            claimaudit.check_link(self.base + "/limited", timeout=5)

    def test_unreachable_host_is_a_failure(self):
        status, detail = claimaudit.check_link("http://127.0.0.1:9/", timeout=2)
        self.assertEqual(status, claimaudit.FAILED)
        self.assertTrue(detail)


class PathTests(unittest.TestCase):
    def test_existing_path(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "contracts"))
            open(os.path.join(root, "contracts", "a.gno"), "w").close()
            status, _ = claimaudit.check_path("contracts/a.gno", root)
            self.assertEqual(status, claimaudit.OK)

    def test_missing_path(self):
        with tempfile.TemporaryDirectory() as root:
            status, detail = claimaudit.check_path("contracts/gone.gno", root)
            self.assertEqual(status, claimaudit.FAILED)
            self.assertIn("not found", detail)


class EvmTests(ServerMixin):
    handler = RpcHandler

    def test_hash_without_rpc_is_unverified_not_ok(self):
        status, detail = claimaudit.check_tx("0x" + "22" * 32, None)
        self.assertEqual(status, claimaudit.UNVERIFIED)
        self.assertIn("not checked against a chain", detail)

    def test_address_without_rpc_is_unverified(self):
        status, _ = claimaudit.check_address("0x" + "11" * 20, None)
        self.assertEqual(status, claimaudit.UNVERIFIED)

    def test_address_with_code(self):
        status, detail = claimaudit.check_address("0x" + "11" * 20, self.base, timeout=5)
        self.assertEqual(status, claimaudit.OK)
        self.assertIn("5 bytes", detail)

    def test_address_without_code(self):
        status, detail = claimaudit.check_address("0x" + "44" * 20, self.base, timeout=5)
        self.assertEqual(status, claimaudit.FAILED)
        self.assertIn("no contract code", detail)

    def test_successful_transaction(self):
        status, detail = claimaudit.check_tx("0x" + "22" * 32, self.base, timeout=5)
        self.assertEqual(status, claimaudit.OK)
        self.assertIn("status success", detail)

    def test_reverted_transaction(self):
        status, detail = claimaudit.check_tx("0x" + "33" * 32, self.base, timeout=5)
        self.assertEqual(status, claimaudit.FAILED)
        self.assertIn("reverted", detail)

    def test_unknown_transaction(self):
        status, detail = claimaudit.check_tx("0x" + "55" * 32, self.base, timeout=5)
        self.assertEqual(status, claimaudit.FAILED)
        self.assertIn("not on this chain", detail)


class CliTests(ServerMixin):
    def _write(self, text, directory=None):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".md", delete=False, encoding="utf-8", dir=directory
        )
        handle.write(text)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def _run(self, argv):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = claimaudit.main(argv)
        return code, buffer.getvalue()

    def test_exit_zero_when_every_claim_resolves(self):
        path = self._write("Link: %s/ok\n" % self.base)
        code, out = self._run([path, "--timeout", "5", "--delay", "0"])
        self.assertEqual(code, 0)
        self.assertIn("1 ok", out)

    def test_exit_one_when_a_claim_fails(self):
        path = self._write("Link: %s/missing\n" % self.base)
        code, out = self._run([path, "--timeout", "5", "--delay", "0"])
        self.assertEqual(code, 1)
        self.assertIn("1 failed", out)

    def test_exit_two_when_the_file_is_missing(self):
        code, _ = self._run(["/nonexistent/file.md"])
        self.assertEqual(code, 2)

    def test_json_output_shape(self):
        path = self._write("Link: %s/ok\n" % self.base)
        code, out = self._run([path, "--timeout", "5", "--delay", "0", "--json"])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload["checked"], 1)
        self.assertEqual(payload["ok"], 1)
        self.assertEqual(payload["failed"], 0)
        self.assertEqual(payload["results"][0]["kind"], "link")

    def test_skip_links_leaves_nothing_to_check(self):
        path = self._write("Link: %s/missing\n" % self.base)
        code, out = self._run([path, "--timeout", "5", "--delay", "0", "--skip", "links"])
        self.assertEqual(code, 0)
        self.assertIn("0 claims", out)

    def test_paths_are_checked_inside_the_documents_own_directory(self):
        with tempfile.TemporaryDirectory() as root:
            open(os.path.join(root, "present.md"), "w").close()
            path = os.path.join(root, "doc.md")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("See `present.md` and `absent.md`\n")
            code, out = self._run([path, "--delay", "0"])
            self.assertEqual(code, 1)
            self.assertIn("absent.md", out)
            self.assertIn("present.md", out)
            self.assertIn("1 ok", out)

    def test_a_429_stops_the_run_instead_of_retrying(self):
        path = self._write(
            "One: %s/limited\nTwo: %s/ok\n" % (self.base, self.base)
        )
        code, out = self._run([path, "--timeout", "5", "--delay", "0"])
        self.assertEqual(code, 1)
        self.assertIn("HTTP 429", out)
        self.assertIn("not requested", out)


if __name__ == "__main__":
    unittest.main()


class StatusEdges(ServerMixin):
    """The status boundaries, and which error is which.

    Mutation testing found these unguarded: a 400 was never requested, a 404 was
    never reached with an expectation set, and a 429 on the GET that follows a
    refused HEAD was never produced. Each of those turns one answer into another:
    a client error into a success, or a missing page into a rate limit.
    """

    def test_400_is_a_failure_not_a_success(self):
        status, detail = claimaudit.check_link(self.base + "/badrequest", timeout=5)
        self.assertEqual(status, claimaudit.FAILED)
        self.assertEqual(detail, "HTTP 400")

    def test_400_with_an_expectation_is_a_failure(self):
        status, detail = claimaudit.check_link(self.base + "/badrequest", timeout=5, expect="x")
        self.assertEqual(status, claimaudit.FAILED)
        self.assertEqual(detail, "HTTP 400")

    def test_404_with_an_expectation_is_a_failure_not_a_rate_limit(self):
        status, detail = claimaudit.check_link(self.base + "/missing", timeout=5, expect="x")
        self.assertEqual(status, claimaudit.FAILED)
        self.assertEqual(detail, "HTTP 404")

    def test_429_after_a_refused_head_is_a_rate_limit(self):
        with self.assertRaises(claimaudit.RateLimited):
            claimaudit.check_link(self.base + "/nohead-limited", timeout=5)

    def test_a_page_that_did_not_redirect_says_nothing_about_a_redirect(self):
        status, detail = claimaudit.check_link(self.base + "/ok", timeout=5, expect="release notes")
        self.assertEqual(status, claimaudit.OK)
        self.assertNotIn("after redirect", detail)


class DispatchTests(unittest.TestCase):
    """An address claim must reach the chain checker, and a transaction hash the
    transaction checker. Mutation testing found this dispatch unguarded: the CLI
    tests never ran a document that held an address or a hash."""

    def _run(self, body):
        import tempfile
        handle = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8")
        handle.write(body)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_an_address_claim_goes_to_the_chain_checker(self):
        from unittest import mock
        path = self._run("Contract: 0x" + "1" * 40 + "\n")
        with mock.patch.object(claimaudit, "check_address", return_value=(claimaudit.OK, "code")) as address:
            claimaudit.run([path], root=".", rpc="http://rpc", timeout=5, delay=0)
        self.assertTrue(address.called)

    def test_a_tx_claim_goes_to_the_transaction_checker(self):
        from unittest import mock
        path = self._run("Deploy: 0x" + "2" * 64 + "\n")
        with mock.patch.object(claimaudit, "check_tx", return_value=(claimaudit.OK, "mined")) as tx:
            claimaudit.run([path], root=".", rpc="http://rpc", timeout=5, delay=0)
        self.assertTrue(tx.called)
