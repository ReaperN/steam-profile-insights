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
   and SteamID for owned-game, recently played, and player-achievement calls;
   game-schema checks send the API key and AppID without the SteamID. Batched
   release-year lookups send AppIDs to the Steam Web API without the API key or
   SteamID. Steam Community receives the configured profile identifier and
   review-page requests. The Steam Store receives AppIDs for reviewed games
   missing from the owned list and for individual release-date fallback requests,
   without the API key or SteamID.
3. **CI environment:** GitHub Actions executes repository code and handles
   build artifacts. Repository secrets must not be exposed to untrusted pull
   requests.

## Threats and Mitigations

| Threat | Mitigation |
| --- | --- |
| API keys, SteamIDs, or vanity names appear in logs | Centralized masking redacts configured identifiers, including an encoded configured vanity when applicable, and `key=` query parameters. Review and owned-game request failures stop the command without printing the request URL. |
| Secrets are committed accidentally | Local users are directed to the OS keyring; environment variables remain an alternative for CI and unattended runs. Generated logs, CSV files, and virtual environments are ignored. |
| Exported text is interpreted as a spreadsheet formula | CSV text beginning with `=`, `+`, `-`, or `@` is prefixed before export. |
| Modified local CSV files contain invalid dashboard data | GUI-only mode validates required columns and core numeric fields, including non-negative playtime and consistent achievement totals. Missing or invalid optional last-played timestamps and release years are treated as unavailable; unsupported game-list sources are rejected. |
| Unexpected Steam JSON breaks processing | Runtime validators reject malformed response structures, non-positive AppIDs, negative playtime, and achievement flags other than 0 or 1. |
| Untrusted HTTP responses consume excessive memory or redirect requests outside the service | External responses are streamed with a 10 MiB limit; HTTPS requests and redirects are restricted to endpoint-specific Steam hosts, and redirects are bounded. |
| Transient API failures cause incomplete results | Achievement, schema, game-title, and release-year batch requests retry transient failures with bounded jittered backoff and consider `Retry-After` on HTTP 429 up to 60 seconds. Failed recent-game and release-year requests are logged; unavailable data remains unavailable and the user is warned. Individual release-date fallback failures are logged and HTTP 429 stops the fallback. |
| Excessive API requests | Achievement requests use a bounded worker pool; selected responses require an additional schema check. Release-year lookups use batches of up to 100 AppIDs. Individual Store release-date and missing-title lookups are each limited to 30 per export and spaced by 0.5 seconds; release-date fallbacks are not attempted for failed batches. |
| Unreliable timestamps or release dates mislead dashboard users | Invalid timestamps and years are not displayed as valid. Local Steam `LastPlayed` values are not used because they can represent installation times. Steam release metadata uses the original date when available, otherwise the Steam date or an unambiguous Store fallback date; unknown dates stay unavailable. |
| Invalid or incomplete review pages produce misleading results | Review page structure is validated, collapsed content is rejected, and an explicitly configured page limit is reported when more reviews are available. |
| Known vulnerable dependencies enter the build | Dependabot monitors pip and GitHub Actions dependencies; CI and release builds run `pip-audit`. |
| Modified workflow actions or unreviewed code gain release permissions | CI and release actions are pinned to commit SHAs; builds run with read-only repository permission and attest artifacts, while a separate publish job alone receives `contents: write`. Release tag creation is restricted to administrators and existing release tags cannot be changed or deleted. Before building, the workflow checks tag/version consistency, main-branch ancestry, dependency audit, syntax, lint, types, and tests. |
| Release artifacts are modified or their contents are unclear | SHA-256 checksums, a CycloneDX SBOM, and GitHub artifact attestations are published with release files. |

## Residual Risks

- Steam API keys remain available to the local process and can be exposed by
  the host environment or other local software.
- Steam Community HTML and its link-preview format can change; unsupported
  formatting may require parser updates.
- Steam responses larger than the configured 10 MiB limit are rejected; an
  unusually large profile may require a deliberate, endpoint-specific limit
  adjustment.
- Runtime validation checks the response contract used by this application but
  does not prove that all Steam fields are semantically correct.
- Steam release dates can be incomplete, inconsistent or region-dependent.
  The Store fallback uses the individual release-date record, which can differ
  from the original release year. The API's last-played timestamp is not
  identified as a session start or end.
- The recently played API covers only a limited period and does not establish
  ownership. Its additional games are stored as a snapshot and excluded from
  owned-game and achievement statistics.
- Missing review titles beyond the 30-title Store lookup limit remain blank in
  the export.
- Release-year fallback checks at most 30 missing games per export; remaining
  years may stay unavailable. Rate limits or other Steam failures can also
  leave the dashboard incomplete.
- Release checks run from the tagged commit and cannot independently protect
  against a malicious administrator creating a tag with a modified workflow.
  Ruleset administrators can change tag protection. The protected `main`
  ruleset requires pull requests and CI, but not a human approval.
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
