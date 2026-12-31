# claimaudit

Audit the checkable claims in a document before you publish it: links, repository paths, contract addresses and transaction hashes. It tells you which ones point at something that exists, and which do not.

```
pipx install claimaudit
```

## Example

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

MIT. Source and issues: https://github.com/bugshunter666/claimaudit
