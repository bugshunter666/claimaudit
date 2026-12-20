#!/usr/bin/env python3
"""claimaudit: audit the checkable claims in a document before you publish it.

Reads a markdown file, pulls out the links, the repository paths written in
backticks, the EVM addresses and the transaction hashes, and reports for each
one whether the evidence exists. It audits evidence, not truth: a link that
resolves is not a claim that is correct.

Exit codes:
    0  every claim resolved, or is reported as unverified
    1  at least one claim failed
    2  usage error, or a file could not be read
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

__version__ = "0.1.0"

URL_RE = re.compile(r"https?://[^\s<>()\[\]\"'`]+")
BACKTICK_RE = re.compile(r"`([^`\n]+)`")
EXPECT_RE = re.compile(r"\{\s*expect\s*:\s*([^}]+)\}")
EVM_ADDRESS_RE = re.compile(r"\b0x[0-9a-fA-F]{40}\b")
EVM_TX_RE = re.compile(r"\b0x[0-9a-fA-F]{64}\b")
PATH_RE = re.compile(
    r"^[\w.@+-]+(?:/[\w.@+-]+)+$"
    r"|^[\w.@+-]+\.(?:gno|go|rs|sol|js|ts|py|md|json|toml|yaml|yml|sh|html|css)$"
)

TRAILING = ".,;:!?)]}'\""

OK = "ok"
UNVERIFIED = "unverified"
FAILED = "failed"
SKIPPED = "skipped"


class RateLimited(Exception):
    """The host answered 429. Stop asking it."""


@dataclass
class Claim:
    kind: str  # link | path | address | tx
    value: str
    line: int
    expect: str | None = None


@dataclass
class Result:
    claim: Claim
    status: str
    detail: str = ""


@dataclass
class Report:
    results: list = field(default_factory=list)

    def add(self, claim: Claim, status: str, detail: str = "") -> None:
        self.results.append(Result(claim=claim, status=status, detail=detail))

    @property
    def failures(self) -> list:
        return [r for r in self.results if r.status == FAILED]

    def count(self, status: str) -> int:
        return sum(1 for r in self.results if r.status == status)

    def as_dict(self) -> dict:
        return {
            "checked": len(self.results),
            "ok": self.count(OK),
            "unverified": self.count(UNVERIFIED),
            "failed": self.count(FAILED),
            "skipped": self.count(SKIPPED),
            "results": [
                {
                    "kind": r.claim.kind,
                    "value": r.claim.value,
                    "line": r.claim.line,
                    "expect": r.claim.expect,
                    "status": r.status,
                    "detail": r.detail,
                }
                for r in self.results
            ],
        }


def _clean_url(url: str) -> str:
    while url and url[-1] in TRAILING:
        url = url[:-1]
    return url


def extract(text: str) -> list:
    """Pull claims out of a markdown document, in the order they appear.

    A link may carry an expectation: https://example.com/page {expect: Release notes}
    The phrase is matched against the page body, case-insensitively.
    """
    claims = []
    seen = set()

    def add(kind: str, value: str, line: int, expect: str | None = None) -> None:
        key = (kind, value)
        if key in seen:
            return
        seen.add(key)
        claims.append(Claim(kind=kind, value=value, line=line, expect=expect))

    for number, raw in enumerate(text.splitlines(), start=1):
        for match in URL_RE.finditer(raw):
            url = _clean_url(match.group(0))
            tail = raw[match.end():]
            expect_match = EXPECT_RE.search(tail)
            expect = expect_match.group(1).strip() if expect_match else None
            add("link", url, number, expect)

        for match in BACKTICK_RE.finditer(raw):
            inner = match.group(1).strip()
            if " " in inner or "://" in inner:
                continue
            if PATH_RE.match(inner):
                add("path", inner, number)

        for match in EVM_TX_RE.finditer(raw):
            add("tx", match.group(0), number)

        for match in EVM_ADDRESS_RE.finditer(raw):
            add("address", match.group(0), number)

    return claims


def _open(url: str, method: str, timeout: float):
    request = urllib.request.Request(
        url,
        method=method,
        headers={"User-Agent": "claimaudit/%s" % __version__, "Accept": "*/*"},
    )
    return urllib.request.urlopen(request, timeout=timeout)


def check_link(url: str, timeout: float = 10.0, expect: str | None = None) -> tuple:
    """Return (status, detail).

    Without an expectation the tool asks for headers only, and says so.
    With an expectation it reads the page and looks for the phrase.
    """
    if expect:
        try:
            with _open(url, "GET", timeout) as response:
                status = response.status
                final = response.geturl()
                body = response.read(400000).decode("utf-8", "ignore")
        except urllib.error.HTTPError as error:
            if error.code == 429:
                raise RateLimited(url)
            return FAILED, "HTTP %d" % error.code
        except Exception as error:  # noqa: BLE001 - reported as a claim failure
            return FAILED, type(error).__name__

        if not 200 <= status < 400:
            return FAILED, "HTTP %d" % status
        if expect.lower() in body.lower():
            note = "" if final == url else " (after redirect to %s)" % final
            return OK, "HTTP %d, content matched %r%s" % (status, expect, note)
        return FAILED, "HTTP %d but the page does not contain %r" % (status, expect)

    try:
        with _open(url, "HEAD", timeout) as response:
            status = response.status
            final = response.geturl()
    except urllib.error.HTTPError as error:
        if error.code == 429:
            raise RateLimited(url)
        if error.code in (403, 405, 501):
            try:
                with _open(url, "GET", timeout) as response:
                    status = response.status
                    final = response.geturl()
            except urllib.error.HTTPError as retry:
                if retry.code == 429:
                    raise RateLimited(url)
                return FAILED, "HTTP %d" % retry.code
            except Exception as error:  # noqa: BLE001 - reported as a claim failure
                return FAILED, type(error).__name__
        else:
            return FAILED, "HTTP %d" % error.code
    except Exception as error:  # noqa: BLE001 - reported as a claim failure
        return FAILED, type(error).__name__

    if not 200 <= status < 400:
        return FAILED, "HTTP %d" % status
    note = "" if final == url else " (redirected to %s)" % final
    return OK, "HTTP %d%s, content not checked (add {expect: ...} to check it)" % (status, note)


def check_path(path: str, root: str) -> tuple:
    full = os.path.join(root, path)
    if os.path.exists(full):
        return OK, "exists under %s" % root
    return FAILED, "not found under %s" % root


def _rpc(url: str, method: str, params: list, timeout: float):
    payload = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    ).encode()
    request = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": "claimaudit/%s" % __version__,
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = json.loads(response.read().decode())
    if "error" in body:
        raise RuntimeError(body["error"].get("message", "rpc error"))
    return body.get("result")


def check_address(address: str, rpc: str | None, timeout: float = 10.0) -> tuple:
    if rpc is None:
        return UNVERIFIED, "40 hex characters; not checked against a chain (pass --evm-rpc)"
    try:
        code = _rpc(rpc, "eth_getCode", [address, "latest"], timeout)
    except Exception as error:  # noqa: BLE001 - reported as a claim failure
        return FAILED, "rpc: %s" % error
    if code in (None, "0x", "0x0"):
        return FAILED, "no contract code at this address on this chain"
    return OK, "contract code present (%d bytes)" % ((len(code) - 2) // 2)


def check_tx(tx_hash: str, rpc: str | None, timeout: float = 10.0) -> tuple:
    if rpc is None:
        return UNVERIFIED, "64 hex characters; not checked against a chain (pass --evm-rpc)"
    try:
        receipt = _rpc(rpc, "eth_getTransactionReceipt", [tx_hash], timeout)
    except Exception as error:  # noqa: BLE001 - reported as a claim failure
        return FAILED, "rpc: %s" % error
    if not receipt:
        return FAILED, "no receipt: the transaction is not on this chain"
    status = receipt.get("status")
    if status == "0x1":
        return OK, "mined, status success, block %s" % receipt.get("blockNumber")
    if status == "0x0":
        return FAILED, "mined but reverted (status 0x0)"
    return OK, "mined, status %s" % status


def run(
    paths,
    root: str | None = None,
    timeout: float = 10.0,
    rpc: str | None = None,
    delay: float = 0.5,
    kinds: set | None = None,
) -> Report:
    """Check every claim in every document.

    Paths are resolved inside the repository that holds each document, unless
    root is given. Requests are spaced by delay seconds, and a 429 stops the
    run instead of retrying.
    """
    report = Report()
    rate_limited = False

    for path in paths:
        document_root = root if root is not None else (os.path.dirname(os.path.abspath(path)) or ".")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()

        for claim in extract(text):
            if kinds is not None and claim.kind not in kinds:
                continue

            if claim.kind == "link":
                if rate_limited:
                    report.add(claim, SKIPPED, "not requested: the run stopped on HTTP 429")
                    continue
                try:
                    status, detail = check_link(claim.value, timeout, claim.expect)
                except RateLimited:
                    rate_limited = True
                    report.add(claim, FAILED, "HTTP 429: the host asked us to slow down")
                    continue
                report.add(claim, status, detail)
                time.sleep(delay)
            elif claim.kind == "path":
                status, detail = check_path(claim.value, document_root)
                report.add(claim, status, detail)
            elif claim.kind == "address":
                status, detail = check_address(claim.value, rpc, timeout)
                report.add(claim, status, detail)
            elif claim.kind == "tx":
                status, detail = check_tx(claim.value, rpc, timeout)
                report.add(claim, status, detail)

    return report


def render(report: Report) -> str:
    labels = {OK: "ok  ", UNVERIFIED: "?? ", FAILED: "FAIL", SKIPPED: "--  "}
    lines = []
    for result in report.results:
        lines.append(
            "%s %-7s line %-4d %s\n       %s"
            % (
                labels.get(result.status, result.status),
                result.claim.kind,
                result.claim.line,
                result.claim.value,
                result.detail,
            )
        )
    lines.append("")
    lines.append(
        "%d claims: %d ok, %d unverified, %d failed, %d skipped"
        % (
            len(report.results),
            report.count(OK),
            report.count(UNVERIFIED),
            report.count(FAILED),
            report.count(SKIPPED),
        )
    )
    return "\n".join(lines)


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="claimaudit",
        description=(
            "Audit the links, repository paths, addresses and transaction hashes a "
            "document claims. Checks that the evidence exists, not that the claim is true."
        ),
    )
    parser.add_argument("files", nargs="*", default=["README.md"], help="markdown files to audit")
    parser.add_argument(
        "--root",
        default=None,
        help="repository root for path checks (default: the directory holding each document)",
    )
    parser.add_argument("--timeout", type=float, default=10.0, help="per-request timeout in seconds")
    parser.add_argument("--delay", type=float, default=0.5, help="seconds between link requests")
    parser.add_argument(
        "--evm-rpc",
        default=None,
        help="JSON-RPC endpoint used to check addresses and transaction hashes",
    )
    parser.add_argument(
        "--skip",
        default="",
        help="comma-separated kinds to skip: links,paths,addresses,txs",
    )
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--version", action="version", version="claimaudit %s" % __version__)
    args = parser.parse_args(argv)

    kind_map = {"links": "link", "paths": "path", "addresses": "address", "txs": "tx"}
    kinds = None
    if args.skip:
        skipped = {kind_map.get(part.strip(), part.strip()) for part in args.skip.split(",")}
        kinds = {"link", "path", "address", "tx"} - skipped

    try:
        report = run(
            args.files,
            root=args.root,
            timeout=args.timeout,
            rpc=args.evm_rpc,
            delay=args.delay,
            kinds=kinds,
        )
    except OSError as error:
        print("claimaudit: %s" % error, file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report.as_dict(), indent=2))
    else:
        print(render(report))

    return 1 if report.failures else 0


if __name__ == "__main__":
    sys.exit(main())
