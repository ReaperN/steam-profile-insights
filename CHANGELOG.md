# Changelog

All notable changes to this project are documented in this file.

The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
uses [Semantic Versioning](https://semver.org/).

## [4.0.0] - 2026-12-28

### Breaking changes in 4.0.0

- Move application modules into the `steam_profile_insights` package. Replace
  previous top-level imports, such as `import api`, with package imports, such
  as `from steam_profile_insights import api`.

### Changed in 4.0.0

- Limit Steam Store lookups for missing review titles to 30 per export and
  space requests by 0.5 seconds.
- Enforce Ruff formatting in CI and release checks.

### Fixed in 4.0.0

- Reject invalid AppIDs, negative playtime, and non-binary achievement flags
  from Steam responses.
- Reject offline achievement exports with inconsistent totals or negative
  playtime.

## [3.1.0] - 2026-12-25

### Added in 3.1.0

- Add a sortable last-played tab with API timestamps in local time.
- Include recently played games missing from the owned-game list, and preserve
  their source for offline dashboards without counting them as owned.
- Include unvetted games in the owned-games request by default; allow opting
  out with `--skip-unvetted-apps=true`.
- Add name/year search, separate last-played and release-year filters, and
  played/owned totals to the last-played tab. Store release years for offline use.
- Check individual Steam Store release dates when batch metadata lacks a year.

### Fixed in 3.1.0

- Ignore local Steam timestamps that can instead represent installation times.

## [3.0.2] - 2026-12-13

### Security in 3.0.2

- Bound Steam HTTP response sizes and restrict requests and redirects to
  endpoint-specific HTTPS hosts.
- Audit dependencies in CI and release builds; pin GitHub Actions to commit
  SHAs and isolate release publishing permissions.
- Validate release tags and publish CycloneDX SBOMs and artifact attestations.
- Require release commits to be on `main` and pass CI-equivalent checks before
  building and publishing release artifacts.

## [3.0.1] - 2026-12-10

### Fixed in 3.0.1

- Update license metadata and the minimum Setuptools version to avoid the
  deprecated license table format when building packages.

## [3.0.0] - 2026-12-10

### Breaking changes in 3.0.0

- Remove the `extract_reviews_playwright` compatibility alias. Use
  `extract_reviews` from `reviews` or `app` instead.

### Fixed in 3.0.0

- Mask Steam vanity identifiers in logs, handle review and owned-game request
  failures without exposing their URLs, and clarify installation and export
  documentation.
- Report CSV export errors without an unhandled traceback and warn when the
  two output files may be inconsistent.
- Confirm games without achievements through Steam game-schema checks for
  observed missing-list and no-stats responses; keep inconclusive data
  unavailable.

## [2.0.1] - 2026-12-03

### Fixed in 2.0.1

- Load bootstrap runtime dependencies from `pyproject.toml` instead of
  maintaining a duplicate package list.

## [2.0.0] - 2026-12-01

### Breaking changes in 2.0.0

- Open the dashboard by default after export. Existing unattended runs must
  pass `--no-gui` to exit without opening a window.

### Added in 2.0.0

- Add a local dashboard for searching reviews and filtering/sorting per-game
  achievement progress, with an adjustable near-completion threshold.
- Open the dashboard automatically after export, with a `--no-gui` option for
  headless runs.
- Add `--gui-only` to reopen one or both existing CSV exports without a new
  Steam request.

### Changed in 2.0.0

- Style the Tkinter dashboard with a dark appearance and blue accents, without
  an additional GUI framework.
- Replace the Playwright review scraper with HTTP and BeautifulSoup, retaining
  Steam link preview text and including spoiler text.
- Fetch all review pages by default, with an optional CLI limit and a warning
  when additional reviews are available.
- Request achievement data for all owned games, including games with no
  recorded playtime.
- Hide dashboard scrollbars whenever their content fits in the visible area.
- Match the native Windows 11 title bar to the dashboard's dark colors.
- Match the near-completion controls and table header hover to the dark theme.
- Classify achievement progress in 5% steps and default the adjustable
  near-completion threshold to 90%.

### Reliability in 2.0.0

- Initialize the local virtual environment before importing runtime
  dependencies and accept the documented `--no-venv` option.
- Preserve existing log entries across application runs.
- Stage both CSV exports before replacing existing output files, preserving
  prior results when CSV generation fails.
- Resolve missing review game titles from the Steam Store for the dashboard
  and CSV export.

### Documentation in 2.0.0

- Explain Steam data flows, external service boundaries, and local CSV handling.
- Document Python helpers and tests, and clarify achievement request limits.

## [1.0.4] - 2026-11-06

### Security in 1.0.4

- Neutralized spreadsheet formula injection in CSV text fields.
- Restricted achievement retries to HTTP 429 and 5xx responses while retaining
  retries for transport and response-validation failures.
- Included `keyring` in automatic virtual-environment dependency installation.
- Avoided replacing API keys and SteamIDs when they occur inside larger
  alphanumeric strings.

## [1.0.3] - 2026-11-06

### Security in 1.0.3

- Added optional operating-system keyring storage for the Steam API key.
- Kept `STEAM_API_KEY` as a fallback for CI and unattended environments.

## [1.0.2] - 2026-11-06

### Added in 1.0.2

- Added module, class, and function docstrings across the Python source and
  test modules.
- Documented the in-code API documentation in the README.

## [1.0.1] - 2026-11-06

### Changed in 1.0.1

- Flattened the source layout so application modules are located directly
  under `src`.

## [1.0.0] - 2026-11-06

### Added in 1.0.0

- Steam review scraping with Playwright.
- Steam Web API integration for owned games and achievements.
- Runtime validation for Steam API response structures.
- Concurrent achievement loading with bounded retries.
- CSV exports for reviews and achievement progress.
- Local virtual-environment bootstrapping.
- Typed application modules with strict Pyright checking.
- Unit tests and sanitized Steam API contract fixtures.
- GitHub Actions CI and tag-based release workflow.
- Dependabot configuration for Python and GitHub Actions dependencies.
- Threat model and MIT licensing.

[4.0.0]: https://github.com/ReaperN/steam-profile-insights/releases/tag/v4.0.0
[3.1.0]: https://github.com/ReaperN/steam-profile-insights/releases/tag/v3.1.0
[3.0.2]: https://github.com/ReaperN/steam-profile-insights/releases/tag/v3.0.2
[3.0.1]: https://github.com/ReaperN/steam-profile-insights/releases/tag/v3.0.1
[3.0.0]: https://github.com/ReaperN/steam-profile-insights/releases/tag/v3.0.0
[2.0.1]: https://github.com/ReaperN/steam-profile-insights/releases/tag/v2.0.1
[2.0.0]: https://github.com/ReaperN/steam-profile-insights/releases/tag/v2.0.0
[1.0.4]: https://github.com/ReaperN/steam-profile-insights/releases/tag/v1.0.4
[1.0.3]: https://github.com/ReaperN/steam-profile-insights/releases/tag/v1.0.3
[1.0.2]: https://github.com/ReaperN/steam-profile-insights/releases/tag/v1.0.2
[1.0.1]: https://github.com/ReaperN/steam-profile-insights/releases/tag/v1.0.1
[1.0.0]: https://github.com/ReaperN/steam-profile-insights/releases/tag/v1.0.0
