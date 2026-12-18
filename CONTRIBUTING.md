# Contributing

StreamMonitor welcomes bug reports, tests, documentation and protocol improvements.

## Setup

1. Fork and clone the repository.
2. Use Python 3.10 or newer.
3. Run `python -m unittest discover -s tests -v`.
4. Make changes in a focused branch, add regression tests, and open a pull request describing the improvement.

Prefer local synthetic streams for examples and tests. Do not share proprietary footage, production usernames, stream keys, tokens, private IP layouts or any confidential URL. Describe failures using sanitized logs.

## Potential improvements

- Validate every HLS rendition and handle byte-range segments accurately.
- Add persistent event storage and opt-in webhook notifications with secret redaction.
- Improve RTMP interoperability and add reproducible integration tests.
- Add optional audio silence and black-frame detection with explicit sampling costs.

Changes should keep the default monitoring mode local and minimize dependencies. The project does not claim existing adoption or production readiness.

For a security vulnerability, use GitHub's private vulnerability reporting if enabled. Otherwise open a minimal issue asking maintainers for a private contact path without exposing exploit details.
