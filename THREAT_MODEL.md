# Threat Model

## Scope

This document describes the security properties and main threats of the Steam
Review & Achievement Scraper. It covers local execution, Steam API requests,
HTTP review scraping, generated files, and CI workflows.

## Assets

- `STEAM_API_KEY`
- `STEAM_ID`
- `STEAM_VANITY`
- Steam review and achievement data
- Generated CSV and log files
- The local Python environment and installed dependencies

## Trust Boundaries

1. **Local environment:** the operating-system keyring, environment variables,
   source code, virtual environment, generated files, and the user account.
2. **Steam services:** Steam Web API responses and Steam Community web pages
   are external inputs and are not trusted blindly. Steam receives the API key
   and SteamID for player API calls; game-schema checks send the API key and
   AppID without the SteamID. Steam Community receives the configured profile
   identifier and review-page requests. The Steam Store receives AppIDs for
   reviewed games missing from the owned game list.
3. **CI environment:** GitHub Actions executes repository code and handles
   build artifacts. Repository secrets must not be exposed to untrusted pull
   requests.

## Threats and Mitigations

| Threat | Mitigation |
| --- | --- |
| API keys, SteamIDs, or vanity names appear in logs | Centralized masking redacts configured identifiers, including an encoded configured vanity when applicable, and `key=` query parameters. Review and owned-game request failures stop the command without printing the request URL. |
| Secrets are committed accidentally | Local users are directed to the OS keyring; environment variables remain an alternative for CI and unattended runs. Generated logs, CSV files, and virtual environments are ignored. |
| Exported text is interpreted as a spreadsheet formula | CSV text beginning with `=`, `+`, `-`, or `@` is prefixed before export. |
| Modified local CSV files contain invalid dashboard data | GUI-only mode validates the expected columns and numeric fields used by the dashboard and reports malformed exports instead of silently displaying incomplete data. |
| Unexpected Steam JSON breaks processing | Runtime validators reject malformed response structures and invalid field types. |
| Transient API failures cause incomplete results | Retry handling covers transient failures, considers `Retry-After` on HTTP 429 up to 60 seconds, and uses capped jittered backoff. |
| Excessive API requests | Achievement requests cover all owned games and use a bounded worker pool; selected responses require an additional schema check. |
| Invalid or incomplete review pages produce misleading results | Review page structure is validated, collapsed content is rejected, and an explicitly configured page limit is reported when more reviews are available. |
| Dependency or workflow changes introduce risk | Dependabot monitors pip and GitHub Actions dependencies; CI runs linting, strict type checks, tests, and syntax checks. |
| Untrusted pull requests access release permissions | Release publishing is restricted to tag pushes and uses a separate workflow with explicit `contents: write` permission. |

## Residual Risks

- Steam API keys remain available to the local process and can be exposed by
  the host environment or other local software.
- Steam Community HTML and its link-preview format can change; unsupported
  formatting may require parser updates.
- Runtime validation checks the response contract used by this application but
  does not prove that all Steam fields are semantically correct.
- The OS keyring protects the API key at rest for local use; the environment
  variable fallback remains exposed to the local process when configured.
- CSV output is not encrypted and should be protected by the host filesystem.
- The two CSV replacements are not atomic as a pair; a failure during the
  second replacement can leave exports from different runs.
- CSV consumers should still treat exported data as untrusted input.
- GUI-only mode reads local CSVs as-is; spreadsheet-safety prefixes remain in
  displayed text and must not be interpreted as evidence that the file is trusted.
- Steam services receive the connecting IP address; generated CSV files are
  written locally and are not uploaded by the application.

## Operational Guidance

- Never place secrets in source code, fixtures, issue reports, or pull requests.
- Prefer `python main.py --configure-api-key` for local use instead of storing
  the API key in an environment variable.
- Use `STEAM_API_KEY` only when keyring access is unavailable or the application
  runs unattended, such as in CI or on a server.
- Use a dedicated Steam API key with the minimum practical exposure.
- Review Dependabot pull requests and run the complete CI workflow before
  merging.
- Create releases only from reviewed commits using annotated version tags.
