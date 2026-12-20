# claimaudit

[![ci](https://github.com/bugshunter666/claimaudit/actions/workflows/ci.yml/badge.svg)](https://github.com/bugshunter666/claimaudit/actions/workflows/ci.yml)

Audit the checkable claims in a document before you publish it: links, repository
paths, contract addresses and transaction hashes. It tells you which ones point at
something that exists, and which do not.

`pipx install git+https://github.com/bugshunter666/claimaudit.git`

## Why

A submission, a README or a report makes small factual promises: this demo link
works, this file is in the repo, this contract is deployed, this transaction
landed. Every one of them is checkable in a second, and a dead one is expensive:
it is the first thing a reviewer clicks. `claimaudit` reads the document, finds
those claims and checks each one, so the review happens before someone else does it.

## Use

```
claimaudit README.md
claimaudit docs/submission.md --root .
claimaudit README.md --evm-rpc https://your-rpc.example --json
```

Run it from the repository the document belongs to. Paths in backticks are
resolved inside that repository, not on your machine.

## What it checks

| Kind | Found as | Checked by |
| --- | --- | --- |
| `link` | `https://...` | an HTTP request; page content too when the link carries an expectation |
| `path` | `` `contracts/escrow.sol` `` | does the file exist inside the repository |
| `address` | `0x` + 40 hex characters | `eth_getCode` against `--evm-rpc`, when you pass one |
| `tx` | `0x` + 64 hex characters | `eth_getTransactionReceipt` against `--evm-rpc`, when you pass one |

Each claim ends in one of four states:

- `ok`: the evidence exists.
- `unverified`: the claim has the right shape but nothing checked it. A transaction
  hash without `--evm-rpc` is reported this way, never as `ok`.
- `failed`: the evidence is missing, or the page does not say what it should.
- `skipped`: the run stopped before reaching it.

## Checking what a link says, not just that it answers

A 200 does not mean the link is right. Soft 404s return 200, login walls return
200, and a moved page can return 200 for something unrelated. Add an expectation
to the link and the tool reads the page and looks for that text:

```markdown
- Live app: https://example.com/app {expect: Dashboard}
```

Without an expectation the tool says so out loud in its own output: `HTTP 200,
content not checked`. It never reports a link as correct when it only knows the
server answered.

## Example

`examples/submission.md` in this repository is a fixture with one dead link and one
missing path, kept there so this output can be reproduced. This is a real run:

```
$ claimaudit examples/submission.md --root .
ok   link    line 6    https://github.com/bugshunter666/unseen
       HTTP 200, content matched 'Find invisible and lookalike characters'
ok   link    line 7    https://github.com/bugshunter666/unseen/blob/main/README.md
       HTTP 200, content not checked (add {expect: ...} to check it)
FAIL link    line 8    https://github.com/bugshunter666/unseen/blob/main/CHANGELOG.md
       HTTP 404
ok   path    line 9    claimaudit.py
       exists under .
FAIL path    line 10   contracts/escrow.sol
       not found under .
??  tx      line 11   0x8f14e45fceea167a5a36dedd4bea2543f0a3b8a1c5d9e2f7b6a4c3d2e1f00917
       64 hex characters; not checked against a chain (pass --evm-rpc)

6 claims: 3 ok, 1 unverified, 2 failed, 0 skipped
```

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Every claim resolved, or was reported as unverified. |
| 1 | At least one claim failed. |
| 2 | Usage error, or a document could not be read. |

`unverified` does not fail the run. If a transaction hash must be checked, pass
`--evm-rpc`; then it is either `ok` or `failed`.

## Options

```
--root DIR       repository root for path checks (default: the document's own directory)
--timeout SECS   per-request timeout, default 10
--delay SECS     seconds between link requests, default 0.5
--evm-rpc URL    JSON-RPC endpoint for addresses and transaction hashes
--skip KINDS     comma-separated: links,paths,addresses,txs
--json           machine-readable report
--version        print the version
```

Requests are spaced by `--delay`. On HTTP 429 the run stops asking that host: the
link that hit the limit is reported as failed and everything after it as skipped,
rather than retrying into a longer ban.

## Limits

- It audits evidence, not truth. A link that resolves and a contract that has code
  prove that those things exist; they do not prove the sentence around them is
  correct.
- Content checking only happens where you write `{expect: ...}`. Without it, a link
  is reported as `HTTP 200, content not checked`.
- The expected text is matched case-insensitively against the first 400 KB of the
  response body. It does not parse the page, so a phrase that appears only inside
  a script or a hidden element still counts as present.
- Chain checks need an RPC endpoint you trust for the chain you mean. The tool does
  not know which chain a hash belongs to, and it cannot tell a testnet deployment
  from a mainnet one unless you point it at that network.
- It does not verify test counts, benchmark numbers or any other prose claim.
- Only markdown is read, and only the four kinds above are extracted.

## Tests

```
python -m unittest discover -s tests
```

The suite runs offline. The links and the JSON-RPC endpoint it checks against are
local servers started by the tests, so nothing depends on the network or on a
machine having a particular setup.

## License

MIT. See `LICENSE`.
