Refs #390: restore safe daily key sweep diagnostics

- [x] One concern in this change.
- [x] The title uses the commit format.
- [x] Tests pass.
- [x] The change keeps scan coverage and decoy protections.
- [x] The change keeps the failure exit for real failures.
- [x] The change does not log paths, findings or secrets.
- [x] The next scheduled run remains to be verified.

Review plan: Review the shell parser and affected tests for safe diagnostics and preserved failure behavior.
