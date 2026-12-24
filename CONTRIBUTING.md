# Contributing to J.A.R.V.I.S. 2.0

## Engineering Standards
1. **Security First:** Never introduce `shell=True` subprocess calls, bypass `SecurityPolicyEngine`, or log unredacted secrets.
2. **Thread Safety:** Protect shared mutable state and SQLite connections with explicit locks; use `CancellationToken` or `threading.Event` for cooperative cancellation.
3. **Verification:** Run `pytest` and `python benchmarks.py` after every change. Separate mocked unit tests from real integration tests.
4. **Documentation:** Update `ARCHITECTURE.md`, `CHANGELOG.md`, and relevant module docstrings when modifying subsystem contracts.
