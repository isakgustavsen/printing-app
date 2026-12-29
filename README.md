# cardprint

Prints ID cards on Evolis card printers for volunteers and accredited people from Fiona Online.

## Running the app

```sh
uv run cardprint
```

You search for a person by name, check the card preview and press **Print card** (or Ctrl+P / Cmd+P).

- **Name:** the name field below the preview is editable, and the card updates as you type. This changes only the printed card, not Fiona. An edited name is highlighted, and **Use Fiona name** puts Fiona's name back. The print log records the name that was printed.
- **Printers:** the list shows Evolis printers found by the Evolis SDK. It always includes **Save to folder**, which writes the exact bitmaps that would be printed, so you can test without a printer.
- **Warnings:** the app warns before printing when there is no photo, no QR code, or no approved badge. It asks for confirmation if the person already has a printed card. Every print is recorded in `print-log.jsonl` in the app data folder (`%LOCALAPPDATA%\cardprint` on Windows, `~/Library/Application Support/cardprint` on macOS).

### Card template

The app uses the **TIFF 2027** template (`src/cardprint/assets/templates/tiff2027/`). The cards are double-sided and **pre-printed** with the festival artwork, one design per badge type:

| Fiona badge type | Card |
|---|---|
| AAA, Staff, Press, Guest, Industry, Affiliated | the card of the same name |
| Parter / Partner | Partner |
| volunteers (Crew, or no badge type) | Staff |

The **Card** row in the app says which pre-printed card to load. Only the variable parts are printed, in black:

- **front:** in the white box, the name on top (largest), then the title (smallest), then the company (a little larger than the title)
- **back:** the QR code in the large white box and the badge or voucher code as text in the small one (see *Codes on the card* below)

The preview shows the artwork, and **Show only what is printed** shows the exact print output. The app warns if a badge type has no design, or if the code is missing in Fiona.

**Double-sided printing.** On an Evolis printer with the flip (duplex) module, both sides print in one job. A printer without it, such as a single-sided Primacy 2 (which Evolis can upgrade with a duplex activation key), prints in **two passes**: the app prints the front, asks the operator to turn the card over and feed it back in card by card, then prints the back with manual card feeding (`GInputTray=MANUAL`). If the back fails, the operator can retry it or give up. The print log records the card once, after both sides, and records a card whose back was abandoned as not printed. The printer status shows "double-sided" or "single-sided only". The first two are also in **Settings > Printer options**; the environment or `.env` takes precedence:

- `CARDPRINT_MANUAL_DUPLEX=0`: refuse two-sided cards on a single-sided printer instead of using two passes
- `CARDPRINT_EVOLIS_MANUAL_INPUT`: where the second pass takes the card from, `MANUAL` (default, card by card) or `FEEDER`
- `CARDPRINT_FOLDER_SINGLE_SIDED=1`: make **Save to folder** act like a single-sided printer, to try the two-pass flow without a printer

Each print logs the printer's model, firmware, `hasFlip` and the duplex and input settings to `cardprint.log`.

**First test print:** print one card of each side on spare stock and check that it lands in the white boxes. If a side comes out upside down, set `"rotate_front_180": true` or `"rotate_back_180": true` in the template. With two passes, the back's orientation also depends on how the card is turned over, so settle on one way and use it every time. On the printing PC, **Settings > Printer options** does the same without editing the bundled template (as do `CARDPRINT_ROTATE_FRONT_180=1` / `CARDPRINT_ROTATE_BACK_180=1` in `.env`, which take precedence). Choices are saved in `options.json` in the app data folder.

**Changing or replacing the template:** the artwork and box positions come from the designer's print-ready PDF:

```sh
uv run --with pypdfium2 --with numpy python scripts/extract_artwork.py \
    TIFF2027-accessCards-260926.pdf src/cardprint/assets/templates/tiff2027 \
    aaa staff press partner guest industry affiliated \
    back-industry back-press back-guest back-screenings back-all-areas
```

It writes one JPEG per page and prints the white boxes in pixels for `template.json` (`front_box`, `back_qr_box`, `back_code_box`). To use another template, create `template.json` in the app data folder or point `CARDPRINT_TEMPLATE` at one. Besides `"layout": "artwork"`, there is the older generated `"layout": "classic"` design (coloured bands, photo, name, badge type and QR code) with `event_title`, `background`, `logo`, `badge_colors` and `show_qr`. See `src/cardprint/card/template.py` for every option.

Cards are drawn at 300 DPI (648×1016 portrait or 1016×648 landscape) and sent to the printer as 1016×648 BMPs; portrait fronts are turned 90° anticlockwise.

### Evolis printer

The Evolis Python SDK (`evolis-sdk`, with the native libevolis for Windows, macOS and Linux) is a project dependency from PyPI, so `uv sync` installs it. To use another copy, set `EVOLIS_SDK_PATH` to the folder that contains `evolis/`. Optional settings:

- `CARDPRINT_EVOLIS_OPEN_MODE`: `AUTO` (default), `DIRECT` or `SUPERVISED`
- `CARDPRINT_EVOLIS_RIBBON`: forces a ribbon type, e.g. `YMCKO`. By default it is read from the printer.

## Fiona connection

`cardprint.fiona` reads people from the Fiona Online xAPI ([spec](https://docs.fiona-online.net/xapi/openapi.json)).

- **Name search is local.** The xAPI has no search endpoint, so `PeopleIndex` loads the name lists of all active guestbooks (accreditations) and volunteer editions, then searches them in memory. The search ignores accents, matches word prefixes, tolerates typos, and also accepts a pasted id.
- **Details on id:** `FionaClient.get_card_holder()` calls `/volunteer/{id}`, or `/accreditation/{id}` and `/accreditation/{id}/badges`. It returns a `CardHolder` with name, organisation, role, badge type, codes, edition and photo.
- **Codes on the card:** for accreditations, the badge on the card (the first approved one) is read again with "Badge on id" (`/accreditation/{id}/badge/{badgeId}`): its `Code` is printed in the code box. If that request fails, the badge list's values are used. Volunteers have no badge record: their `VoucherCode` goes in the code box. The **QR code** is `QrCodeOnBadge` for both (accreditations return it too, although the spec documents it only for volunteers). Long codes wrap over several lines in the code box.
- **Photos:** the `FavoriteImageAttachment` token is exchanged through `/attachment/{token}` for a temporary S3 URL (valid about 15 minutes), then downloaded.

Try it against a real instance (secrets come from env vars or Infisical, see below):

```sh
uv run python -m cardprint.fiona sources
uv run python -m cardprint.fiona search "joe cole"
uv run python -m cardprint.fiona show volunteer <id> --photo photo.png
```

## Secrets (Infisical)

`cardprint.secrets` resolves `FIONA_XAPI_URL` and `FIONA_XAPI_KEY` (and any later secrets) in this order:

1. **Environment variables.** This also covers the Infisical CLI:
   `infisical run --env=prod --path=/ -- uv run python -m cardprint.fiona sources`
2. **Infisical's REST API**, with a machine identity (Universal Auth). The app logs in with the client id and secret, then reads each secret by name. The identity comes from these variables, or else from a setup code saved in the app (see below):

| Variable | |
|---|---|
| `INFISICAL_UNIVERSAL_AUTH_CLIENT_ID` | machine identity client id |
| `INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET` | machine identity client secret |
| `INFISICAL_PROJECT_ID` (or `INFISICAL_PROJECT_SLUG`) | project |
| `INFISICAL_ENVIRONMENT` | default `prod` |
| `INFISICAL_SECRET_PATH` | default `/` |
| `INFISICAL_HOST` | server URL, e.g. `https://infisical.example.com` (required) |

For development, put these in a `.env` file (copy `.env.example`). The app loads it on startup: `$CARDPRINT_ENV_FILE` if set, otherwise `.env` in the folder you run it from, otherwise `.env` in the app data folder. Variables already set in the environment take precedence.

### Setup codes (printing computers)

A printing computer needs no `.env`. When nothing is configured, the app asks for a **setup code**, which holds the Infisical server and machine identity as one string. It checks the code against Infisical and Fiona, then saves it in the operating system's credential store (Windows Credential Manager, or the Keychain on macOS). **Settings > Fiona connection** replaces it later.

1. In Infisical, create a new client secret on the machine identity for each computer, named after it. A lost computer can then be revoked without affecting the others.
2. Make the code. This asks for the Infisical server URL, the client id, the client secret and the project id:
   ```sh
   uv run python -m cardprint.setup_code
   ```
3. Send the code through a password manager or another secure channel. It is encoded, **not encrypted**: anyone who has it can read the secrets.

Never put a setup code or credentials in a build: the releases of this repository are public. If `.env` or the environment has the settings, they take precedence over a saved code.

Give the machine identity read-only (Viewer) access to just the environment and folder the app needs.

## Development

```sh
uv run pytest
```

## Windows and macOS apps (distribution)

The app ships as zipped apps for **Windows** (`CardPrint.exe` in a folder) and **macOS** (`CardPrint.app`, separate builds for Apple silicon and Intel; macOS 15 or newer), built with PyInstaller (`packaging/cardprint.spec`). PyInstaller does not cross-compile, so GitHub Actions (`.github/workflows/build.yml`) builds each on its own OS, on every push to `main`, on pull requests and on demand:

1. installs with uv, runs the tests and builds the app
2. runs `CardPrint --self-test self-test.json` on the packaged app: template and fonts, a test card, the Evolis SDK and its native library, the main window and the credential store
3. zips the app with `README.txt` (setup steps, from `packaging/README-windows.txt` / `README-macos.txt`), and uploads it as the **CardPrint-windows-x64**, **CardPrint-macos-arm64** or **CardPrint-macos-x64** artifact

**Printing from a Mac** needs Evolis' macOS driver, which has not installed on every Mac we tried. Without it, search, preview and **Save to folder** still work. Use Windows for the real print runs unless the printer has been tested on that Mac.

**Releases:** set `version` in `pyproject.toml`, then push a matching tag (e.g. `v0.2.0`). When all builds pass, the workflow publishes a GitHub release with all three zips. It fails if the tag and the version differ.

On the printing computer, the operator starts the app and pastes a setup code (see *Setup codes* above). A `.env` next to `CardPrint.exe` (Windows only) or in the app data folder (`%LOCALAPPDATA%\cardprint`, `~/Library/Application Support/cardprint`) also works. Neither is ever included in a build. The app logs to `cardprint.log` in the app data folder. `CardPrint --self-test report.json` writes a diagnostics report, which shows whether the settings were found but never their values, and `--version` prints the version.

The apps are not code-signed. Windows shows "Windows protected your PC" (More info → Run anyway), and macOS blocks the first start (System Settings → Privacy & Security → Open Anyway). After an update, macOS may also ask again for access to the saved setup code. The README in each zip explains this. Avoiding it needs a code-signing certificate (Windows) or an Apple Developer account for signing and notarization (macOS).
