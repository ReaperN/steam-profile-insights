# Steam Profile Insights

[![CI](https://github.com/ReaperN/steam-profile-insights/actions/workflows/ci.yml/badge.svg)](https://github.com/ReaperN/steam-profile-insights/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.13%2B-blue.svg)](https://www.python.org/)
[![Pyright](<https://img.shields.io/badge/type%20checking-Pyright%20strict-4B32C3.svg>)](https://microsoft.github.io/pyright/)
[![Latest Release](https://img.shields.io/github/v/release/ReaperN/steam-profile-insights)](https://github.com/ReaperN/steam-profile-insights/releases/latest)
[![License](https://img.shields.io/github/license/ReaperN/steam-profile-insights)](LICENSE)

A standalone Python utility that exports Steam reviews and achievement
progress to CSV files.

It is intended for Steam users, Steam Hunters users, and review writers who
want to inspect their own Steam reviews and achievement progress. Steam
Hunters users can use the exported achievement data alongside their profile
and game statistics, while review writers can use the review export to
review, search, and analyze their published reviews.

Example Steam Hunters profile:
[ReaperN on Steam Hunters](https://steamhunters.com/id/Reaper_N/games?sort=completionstate)

The application:

- fetches publicly accessible Steam reviews over HTTP
- loads the user's games through the Steam Web API
- fetches achievements for all owned games concurrently, including games with no
  recorded playtime
- retries transient achievement-request failures
- writes reviews and achievement data to separate CSV files
- opens a local dashboard after a successful export

The project targets Python 3.13 and bootstraps a local virtual environment
automatically when run outside one.

## Features

- Browser-free review scraping with Requests and BeautifulSoup
- Steam link preview text and spoiler text included in review exports
- Steam Web API integration
- Include Steam's unvetted games (including profile-limited games) by default;
  optionally exclude them from the owned-games API request
- Tkinter dashboard with a dark appearance and blue accents for searching
  reviews and filtering/sorting per-game achievement progress
- A sortable "Zuletzt gespielt" tab with local date, time and UTC offset
- Search games by name or year and filter independently by last-played and
  release year; show the number of played games in the owned library
- `--gui-only` option to reopen existing CSV exports without contacting Steam
- Native dark dashboard title bar on Windows 11; other platforms use their
  window manager's styling
- Achievement progress messages in 5% steps, with a configurable "nearly
  complete" threshold (90% by default)
- `--no-gui` option for headless or CSV-only runs
- Parallel achievement requests with `ThreadPoolExecutor`
- One HTTP session per worker thread
- Retry handling for timeouts, HTTP 429, HTTP 5xx, and other transient errors
- Secret masking in log output
- Rotating application logs
- Defensive AppID parsing
- Progress display with `tqdm`
- Graceful `Ctrl+C` shutdown
- CSV output suitable for spreadsheets, pandas, and Power BI

## Requirements

- Python 3.13 or newer (CI tests Python 3.13)
- A Steam Web API key
- A Steam64 ID
- A Steam vanity name
- Internet access when running the scraper
- Tkinter for the dashboard (usually included with Python; some Linux
  installations require a separate Tk package)

The required runtime packages are:

- `beautifulsoup4`
- `keyring`
- `requests`
- `tenacity`
- `tqdm`

Development tools are declared in `pyproject.toml`:

- `pytest`
- `pyright`
- `ruff`

The Python modules include API documentation through module, class, and
function docstrings.

## Configuration

The application reads these environment variables:

| Variable        | Description                                           |
| --------------- | ----------------------------------------------------- |
| `STEAM_API_KEY` | Steam Web API key fallback for CI and unattended runs |
| `STEAM_ID`      | Steam64 ID of the account                             |
| `STEAM_VANITY`  | Steam vanity name used for review URLs                |

### Preferred: operating-system keyring

For local use, the recommended method is to store the Steam API key in the
operating-system keyring. This avoids keeping the key in shell profiles or
persistent environment variables.

From the project directory, run:

```powershell
python main.py --configure-api-key
```

The command prompts for the key without displaying it and stores it in the
native secure storage:

- Windows: Credential Manager
- macOS: Keychain
- Linux: the configured Secret Service or KWallet backend

The application checks the keyring first on every run. After configuring the
key, set only the non-secret profile values and start the application:

```powershell
setx STEAM_ID "7656119XXXXXXXXXX"
setx STEAM_VANITY "YourVanityName"
python main.py
```

Open a new terminal after using `setx`. If the keyring is unavailable or has no
stored key, the application falls back to `STEAM_API_KEY`; this fallback is
intended for CI, servers, and other unattended environments.

### Alternative: environment variables

Use environment variables when the application runs in CI, on a server, or
in another unattended environment.

#### Windows PowerShell

```powershell
setx STEAM_API_KEY "YOUR_API_KEY_HERE"
setx STEAM_ID "7656119XXXXXXXXXX"
setx STEAM_VANITY "YourVanityName"
```

Restart VS Code or open a new terminal after using `setx`.

On Windows, if a setting is absent from the process environment, the application
also checks the current user's environment in the Windows registry. A non-empty
process environment value takes precedence, so a new terminal may still be needed
to pick up a changed value.

To verify the variables in a new PowerShell session:

```powershell
if ($env:STEAM_API_KEY) { "STEAM_API_KEY is set" }
if ($env:STEAM_ID) { "STEAM_ID is set" }
if ($env:STEAM_VANITY) { "STEAM_VANITY is set" }
```

The application checks that all three values are present before starting the
workflow. Missing values raise a `ConfigurationError`.

#### macOS/Linux

Set the environment variables in the current shell:

```bash
export STEAM_API_KEY="YOUR_API_KEY_HERE"
export STEAM_ID="7656119XXXXXXXXXX"
export STEAM_VANITY="YourVanityName"
```

To keep them available in future shell sessions, add the exports to your
shell profile, such as `~/.bashrc` or `~/.zshrc`. Do not commit that file or
share its contents because it contains your API key.

Verify the variables with:

```bash
test -n "$STEAM_API_KEY" && echo "STEAM_API_KEY is set"
test -n "$STEAM_ID" && echo "STEAM_ID is set"
test -n "$STEAM_VANITY" && echo "STEAM_VANITY is set"
```

The application validates all three values before starting the workflow.
Missing values raise a `ConfigurationError`.

## Installation and Usage

### Automatic setup

Run the script with Python 3.13:

```text
python main.py
```

When started outside a virtual environment, the script creates the local
`venv` and installs runtime dependencies if the environment does not exist,
then restarts itself inside it. This keeps the global Python installation free
of project dependencies.
After updating an existing checkout, install new dependencies into its
existing environment if needed (on Windows):

```powershell
.\venv\Scripts\python -m pip install .
```

On macOS/Linux, use `./venv/bin/python -m pip install .` instead.

### Existing environment

Skip automatic bootstrapping when dependencies are already installed:

```text
python main.py --no-venv
```

The same behavior can be selected with:

Windows PowerShell:

```powershell
$env:NO_VENV_BOOTSTRAP = "1"
python main.py
```

macOS/Linux:

```bash
NO_VENV_BOOTSTRAP=1 python main.py
```

This option assumes that the current Python environment already contains the
runtime dependencies.

The dashboard opens automatically after the CSV files are saved. To run
without a desktop window, pass `--no-gui`:

```powershell
python main.py --no-gui
```

The CSV export still completes normally. If Tkinter is unavailable, the
application reports the dashboard issue after saving the files.

To reopen the dashboard without a new Steam request or export, run:

```powershell
python main.py --gui-only
```

The dashboard loads `steam_reviews.csv` and `steam_achievements.csv` from the
current working directory. Either file is sufficient; missing data is shown as
empty. If neither exists, run the application normally first. The CSVs are
not modified, and no Steam credentials are required for this mode. Text is
displayed as stored, including any spreadsheet-safety prefix; playtime is
reconstructed from the exported rounded hours.

The "Zuletzt gespielt" tab uses Steam's `rtime_last_played` when available.
This timestamp is not identified as a session start or end. Missing or invalid
values appear as "Nicht verfügbar". Local `LastPlayed` values are not used:
they can reflect installation rather than play. Previously exported local
timestamps are also ignored.

The tab additionally includes games returned by `GetRecentlyPlayedGames` but
missing from `GetOwnedGames`. Steam's recent list covers the two weeks before
the export; when no exact timestamp is provided, such a game is labeled
"Nicht verfügbar (kürzlich)" and sorted with other unavailable timestamps.
These entries do not count as owned games and are not included in achievement
statistics. They and their source are saved in the achievements CSV for offline
use, so the recent indicator refers to the time of export, not the current time.
If the recent-games request fails, a warning is shown and logged. Older CSVs
without last-played columns show unavailable timestamps until a new export.

The tab's search accepts game names and years; the two year filters can be
combined and include an option for missing values. The last-played year is
derived from the timestamp in the system's local time zone. It is not a history
of every year in which the game was played. Release years come from Steam's
store metadata: the original release date is preferred, with the Steam release
date used when the original is unavailable. Steam's dates may be incomplete or
region-dependent; the lookup uses its US store context. For games missing a
year in a successful batch response, the app checks Steam Store's individual
release-date records, up to 30 per export. It stops those checks if rate
limited; failed batches are not expanded into individual requests. This
fallback uses the Store's individual release-date record, which can differ from
the original release year. Upcoming or unknown release dates appear as
unavailable. Release years are saved in the
achievements CSV; old exports need a new online export to populate them.
The played count is the number of owned-list entries with positive recorded
playtime divided by the owned-list total. Recently played-only entries are
excluded because ownership is not established by that API.

By default, the owned-games request sends `skip_unvetted_apps=false`, including
unvetted games such as those with limited profile features. To request Steam's
filtered list instead, run:

```powershell
python main.py --skip-unvetted-apps=true
```

Use `--skip-unvetted-apps=false` to explicitly include them again. The option
applies only to `GetOwnedGames`: the separate recent-games API does not provide
the same filter, so a recently played game omitted from the owned list may
still appear in the "Zuletzt gespielt" tab. This option cannot be used with
`--gui-only`, which reads an existing snapshot without making an API request.

The review scraper processes all available review pages by default. To limit
the export, pass `--max-review-pages`, for example
`python main.py --max-review-pages 50`. When a limit is set, the scraper checks
the next page and prints and logs a warning if more reviews remain; the export
then contains only the reviews within the limit.
Spoiler text is included. Link preview text is included when Steam supplies it
in the page; otherwise the original link is retained. Unsupported collapsed
review content stops the export instead of silently saving incomplete text.

Achievement progress uses 5% ranges below the adjustable near-completion
threshold, which defaults to 90%. The final range is shortened when the
threshold falls between 5% boundaries; progress at or above the threshold is
shown as "Nearly complete" until 100%, which is shown as "Completed".

After installing the package into the local project environment, activate the
environment and start the installed console command.

Windows PowerShell:

```powershell
.\venv\Scripts\python.exe -m pip install -e .
.\venv\Scripts\Activate.ps1
steam-exporter
```

macOS/Linux:

```bash
./venv/bin/python -m pip install -e .
source ./venv/bin/activate
steam-exporter
```

The installed console command does not create a virtual environment itself.
Using the project `venv` keeps the package, its dependencies, and the command
out of the global Python installation.

### Install the release wheel

Download the version 3.1.0 wheel from the
[GitHub Release](https://github.com/ReaperN/steam-profile-insights/releases/tag/v3.1.0)
page and install it into a virtual environment:

Windows PowerShell:

```powershell
py -3.13 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install .\steam_review_achievement_scraper-3.1.0-py3-none-any.whl
steam-exporter
```

For a headless run, use `steam-exporter --no-gui`.

macOS/Linux:

```bash
python3.13 -m venv venv
source ./venv/bin/activate
python -m pip install ./steam_review_achievement_scraper-3.1.0-py3-none-any.whl
steam-exporter
```

The wheel installation installs the Python dependencies. Configure the Steam
profile environment variables and an API key in the keyring or environment
before running an export.

### Run directly from the project environment

Windows:

```powershell
.\venv\Scripts\python.exe main.py
```

macOS/Linux:

```bash
./venv/bin/python main.py
```

The main workflow is:

1. scrape reviews
2. load the owned game list
3. resolve missing review game titles through the Steam Store
4. request achievements for all owned games, including games with no recorded
   playtime
5. write the CSV files
6. open the dashboard unless `--no-gui` was specified

## Retry Behavior

Achievement requests allow up to three retries after the initial request.

- HTTP 401, 400, 403, 404, 409, 410, and 422 are not retried because they
  indicate invalid, unauthorized, or otherwise non-transient requests.
- For individual games, HTTP 403 may be caused by privacy settings, but the
  status alone does not confirm the cause. Achievement fields remain empty.
- HTTP 429 uses the `Retry-After` header when available, capped at 60 seconds.
- HTTP 5xx responses, timeouts, and other transient transport or validation
  failures use exponential backoff with full jitter.
- Backoff delays are capped to prevent a single request from blocking
  indefinitely.

Achievement requests are made for every owned game, including games with zero
recorded playtime. This increases the number of requests; concurrency is bounded
and transient failures are retried. Failed achievement requests are logged and
represented by empty achievement fields in the output.

An empty player achievement list is exported as `0/0`. For the observed
success-without-achievements response and the specific HTTP 400 "Requested app
has no stats" response, the application makes an additional Steam game-schema
request. If that schema confirms no achievements, the export records `0/0` and
the dashboard shows **No achievements**. An unavailable or inconclusive schema
leaves the achievement fields empty and the dashboard shows **Unavailable**.
Schema requests use the same retry policy and can increase the number of API
requests.

Run a new export to update existing CSVs with these classifications;
`--gui-only` displays the existing files without contacting Steam.

## Output Files

The script writes these files in the current working directory:

| File                     | Contents                                                              |
| ------------------------ | --------------------------------------------------------------------- |
| `steam_reviews.csv`      | `AppID`, game title, and review text                                  |
| `steam_achievements.csv` | AppID, title, playtime, achievement totals, completion and last-played data |
| `log.txt`                | Application log                                                       |

Both CSVs are fully written to temporary files before replacing the existing
outputs. A failure while generating either CSV leaves the previous files
untouched. The replacements are separate operations: if the second replacement
fails, the two CSVs can contain data from different runs. Export write errors stop
the command with a warning and are recorded in the log. The log uses a rotating
file handler with up to three backup files.

Review text and game names are untrusted input. Values beginning with `=`, `+`,
`-`, or `@` are prefixed before export to prevent spreadsheet formula
execution. Treat the CSV files as data rather than executable content.

## Data Sources and Privacy

The application contacts three Steam services:

- The Steam Web API receives the configured API key and SteamID when the
  application requests owned games, recently played games, and achievement
  data. Additional game-schema checks send the API key and AppID, but not the
  SteamID. Batched store metadata requests send AppIDs but neither the API key
  nor the SteamID. Individual Store release-date fallback requests also send
  AppIDs without the API key or SteamID.
- Steam Community receives requests for the configured vanity profile's
  review pages.
- The Steam Store receives AppIDs for reviews whose game titles are absent from
  the owned game list. Unavailable titles are logged and left blank in the CSV.

These services also receive the connecting IP address. Review text and game
data are written to CSV files on the local machine; the application does not
upload those export files. Steam API responses are validated before use, while
the review scraper depends on the Steam Community page structure and may need
updates if that structure changes. The dashboard uses the collected data
locally and makes no additional Steam requests.

## Development

Create or use the project virtual environment and install the development
tools.

Windows PowerShell:

```powershell
.\venv\Scripts\python.exe -m pip install -e ".[dev]"
```

macOS/Linux:

```bash
./venv/bin/python -m pip install -e ".[dev]"
```

After installation, run the same platform-independent quality checks:

Windows PowerShell:

```powershell
.\venv\Scripts\Activate.ps1
```

macOS/Linux:

```bash
source ./venv/bin/activate
```

Then run:

```text
python -m ruff format --check main.py src tests
python -m ruff check main.py src tests
python -m pyright
python -m compileall -q main.py src tests
python -m pytest
```

The test suite does not access Steam or require a browser. It includes:

- configuration and secret-masking tests
- retry behavior tests
- CSV export and zero-achievement edge-case tests
- offline CSV loading and dashboard tests
- source-entry bootstrap and command-line option tests
- mocked Steam game-list and achievement API tests
- HTTP review parsing and pagination tests with mocked responses
- contract tests using sanitized Steam response fixtures
- runtime validation for game and achievement response structures

## Continuous Integration

GitHub Actions is configured in
[`.github/workflows/ci.yml`](.github/workflows/ci.yml). On pushes and pull
requests it runs on Python 3.13 and performs:

1. syntax compilation
2. Ruff linting
3. strict Pyright type checking
4. pytest

## Security-minded Engineering

Security is treated as an engineering concern throughout the project:

- threat modeling documents assets, trust boundaries, mitigations, and
  residual risks
- configured API keys are masked in logged messages and can be stored in the
  operating-system keyring for local use
- external Steam responses are validated before processing
- external HTTP responses have size limits and endpoint-specific HTTPS
  redirect allowlists
- user-controlled CSV text is sanitized against spreadsheet formula injection
- retry behavior distinguishes transient failures from permanent HTTP errors
- CI and release builds use least-privilege permissions, SHA-pinned actions,
  and dependency auditing; only the separate publish job receives
  `contents: write`
- release assets include SHA-256 checksums, a CycloneDX SBOM, and GitHub
  artifact attestations
- Dependabot, `SECURITY.md`, and the documented reporting process support
  ongoing maintenance and responsible disclosure

## Releases and Dependency Updates

See [CHANGELOG.md](CHANGELOG.md) for the project history.

Releases are created from reviewed version tags matching `v*.*.*`, for
example:

```text
git tag -a v1.0.0 -m "Release v1.0.0"
git push origin v1.0.0
```

Only repository administrators can create `v*` tags, and existing `v*` tags
cannot be moved or deleted without changing the repository rulesets. The release
workflow verifies that the tagged commit is in the protected `main` history and
the tag matches the project version. Syntax, lint, type, test, and dependency
audit checks must pass before the build and automatic publication. The release
includes the Python 3.13 wheel, source archives, checksums, a CycloneDX SBOM,
and GitHub artifact attestations. It does not publish to PyPI.

Dependabot checks Python and GitHub Actions dependencies weekly. Dependency
updates still require review and passing CI before they are merged.

Security assumptions and residual risks are documented in
[THREAT_MODEL.md](THREAT_MODEL.md).

For vulnerability reporting, see [SECURITY.md](SECURITY.md). Development
setup and contribution guidelines are documented in
[CONTRIBUTING.md](CONTRIBUTING.md). Community expectations are documented in
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## License

This project is available under the [MIT License](LICENSE).

## Project Files

| Path                            | Purpose                                                          |
| ------------------------------- | ---------------------------------------------------------------- |
| `main.py`                       | Backward-compatible executable entry point                       |
| `src/`                          | Application modules in the source layout                         |
| `src/config.py`                 | Configuration and secret wrapper                                 |
| `src/models.py`                 | Typed game and achievement models                                |
| `src/api.py`                    | Steam API clients, retries, and response validation              |
| `src/reviews.py`                | Browser-free Steam review scraper                                |
| `src/exports.py`                | CSV export and offline dashboard data loading                    |
| `src/dashboard.py`              | Desktop dashboard, filtering, and sorting                        |
| `src/app.py`                    | Workflow orchestration                                           |
| `src/bootstrap.py`              | Local virtual-environment bootstrap                              |
| `src/logging_utils.py`          | Logging and secret masking                                       |
| `tests/test_main.py`            | Unit and isolated integration-style tests                        |
| `tests/test_reviews.py`         | Review parsing and pagination tests                              |
| `tests/test_dashboard.py`       | Dashboard behavior and GUI tests                                 |
| `tests/fixtures/`               | Sanitized Steam API response fixtures                            |
| `pyproject.toml`                | Packaging, dependencies, pytest, Ruff, and Pyright configuration |
| `.github/workflows/ci.yml`      | Automated quality checks                                         |
| `.github/workflows/release.yml` | Tag-based GitHub Release workflow                                |
| `.github/dependabot.yml`        | Automated dependency update proposals                            |
| `SECURITY.md`                   | Security vulnerability reporting policy                          |
| `CONTRIBUTING.md`               | Development setup and contribution workflow                      |
| `CODE_OF_CONDUCT.md`            | Community participation standards                                |
| `THREAT_MODEL.md`               | Assets, trust boundaries, mitigations, and residual risks        |
| `.vscode/settings.json`         | Selects the project virtual environment in VS Code               |

## Logging and Secrets

The logging wrapper masks configured API keys, SteamIDs, and vanity names, and
redacts `key=` query parameter values in logged messages. If a configured vanity
contains characters that require URL encoding, its encoded form is masked too.
Steam Community `/id/` URL segments and standalone relative `/id/` paths are
also masked even when they do not match the configured vanity. Review network
request failures and owned-game request or response-validation failures are
logged and stop the command without printing the request URL. Invalid or
unsupported review pages can still raise a parsing error.

Do not commit API keys, generated CSV files, logs, or the local virtual
environment. These generated or sensitive files are excluded by `.gitignore`.

## Deliberately Excluded Features

The following features are intentionally outside the current scope:

- achievement caching, because achievement definitions can change
- global achievement statistics for unplayed games
- JSON export
- additional Steam metadata such as genre or publisher
- packaging for distribution through PyPI
- network-dependent tests
