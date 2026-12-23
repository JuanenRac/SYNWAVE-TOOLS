# Changelog

All notable changes to this project are documented here.

## [Unreleased]

### Added

- Documentation of the tests (`docs/TESTING.md`).
- Frequency plan calculator (`python -m synwave_tools.frequency_plan`): where the carriers of a profile, their images, harmonics and third order products fall, with BLOCK and WARNING findings; the converter figures are read from a private file outside the repository. Calculation only, never "validated"; host tests.
- Log checker (`python -m synwave_tools.records`): JSON records, one per line, against a schema read from a SYNWAVE-CORE checkout, and missing or repeated event sequence numbers.

### Added

- Screenshots in the README files (`docs/screenshots`), with `tools/screenshots.py` and the `Screenshots` workflow that take them again. They show the real output over the manifests of the public repositories.
- Tests for the manifest scan: unreadable, truncated, binary and incomplete manifests, name mismatch, ignored entries, missing folder and ordering.

### Fixed

- The manifest scan turns the name, the version and the maturity into text, so a manifest that holds a number, a null or a list in one of them no longer breaks the printed table; covered by a test.

### Changed

- The name and e-mail of the author are now in the file headers and in an author section of the README in the eight languages.
- README (eight languages): SYNWAVE-UPDATER added to the related repositories.
- The workflows use the newer pinned versions of the actions they call.

### Fixed

- The manifest scan treats a manifest that is valid JSON but not an object as invalid and keeps scanning the other checkouts; regression test.

## [0.0.1]

- Repository skeleton: Command that reads the manifests of the SYNWAVE checkouts and reports problems; tests.
