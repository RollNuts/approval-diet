# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- Engagement analytics (`pipeline analyze`): like/save/share/comment/
  follower rates from the metrics ledger, per-topic/format/hook/channel
  rankings with small-sample shrinkage and confidence labels, trend,
  and a next-topic shortlist with UCB-style exploration bonus and a
  diversity penalty for recent repeats. Ledger gains `topic`, `format`
  and `hook` columns; legacy ledgers still read. 12 new tests (88 total).

## [0.1.0] - 2026-12-12

### Added

- Risk classification for agent actions: `auto` / `batch` / `ask` / `deny`,
  fail-closed, with per-dimension floors (reversibility, externality,
  money, publicity, credentials, destructiveness, blast radius).
- One-shot authorizations bound to a SHA-256 action fingerprint;
  replay and payload substitution are refused.
- Daily approval digest: reversible edits share one batch review,
  publishing and spending stay individual.
- Time-limited scopes (grants) with expiry, action caps, and revocation.
- SQLite audit log and statistics, including estimated interruptions
  avoided.
- GitHub Issues queue parsing with a WIP limit, issue templates, and a
  label catalog.
- Generic content pipeline: channel rules as data, mechanical QC gates,
  duplicate refusal against a metrics ledger, posting as an ordinary
  `publish.public` proposal.
- 76 offline tests; CI on Ubuntu and Windows with Python 3.11 and 3.13.
