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
- **back:** the QR code in the large white box and the same code as text in the small one (see *Codes on the card* below)

The preview shows the artwork, and **Show only what is printed** shows the exact print output. The app warns if a badge type has no design, or if the code is missing in Fiona.

**First test print:** print one card of each side on spare stock and check that it lands in the white boxes. If a side comes out upside down, set `"rotate_front_180": true` or `"rotate_back_180": true` in the template.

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
- **Codes on the card:** for accreditations, the badge on the card (the first approved one) is read again with "Badge on id" (`/accreditation/{id}/badge/{badgeId}`): its `Code` is both the QR code and the code printed under it. If that request fails, the badge list's values are used. Volunteers have no badge record: their `VoucherCode` is used for both. Long codes wrap over several lines in the code box.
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
2. **Infisical's REST API**, with a machine identity (Universal Auth). The app logs in with the client id and secret, then reads each secret by name. It is used when these are set:

| Variable | |
|---|---|
| `INFISICAL_UNIVERSAL_AUTH_CLIENT_ID` | machine identity client id |
| `INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET` | machine identity client secret |
| `INFISICAL_PROJECT_ID` (or `INFISICAL_PROJECT_SLUG`) | project |
| `INFISICAL_ENVIRONMENT` | default `prod` |
| `INFISICAL_SECRET_PATH` | default `/` |
| `INFISICAL_HOST` | default `https://secrets.gustavsen.app` (our self-hosted Infisical) |

Put these in a `.env` file (copy `.env.example`). The app loads it on startup: `$CARDPRINT_ENV_FILE` if set, otherwise `.env` in the folder you run it from, otherwise `.env` in the app data folder. Variables already set in the environment take precedence.

Give the machine identity read-only (Viewer) access to just the environment and folder the app needs.

## Development

```sh
uv run pytest
```

## Windows app (distribution)

The app ships as a zipped Windows folder with `CardPrint.exe`, built with PyInstaller (`packaging/cardprint.spec`). PyInstaller does not cross-compile, so the Windows build runs on GitHub Actions (`.github/workflows/build.yml`), on every push to `main`, on pull requests, and on demand:

1. installs with uv, runs the tests and builds `dist/CardPrint/`
2. runs `CardPrint.exe --self-test self-test.json` on the packaged app: template and fonts, a test card, the Evolis SDK and its `evolis.dll`, and the main window
3. zips the folder with `README.txt` (setup steps for the printing PC, from `packaging/README-windows.txt`) and `.env.example`, and uploads it as the **CardPrint-windows-x64** artifact

To publish a release, set `version` in `pyproject.toml`, then push a matching tag (e.g. `v0.2.0`). The workflow attaches the zip to a GitHub release, and fails if the tag and the version differ.

On the printing PC, `.env` goes next to `CardPrint.exe` (or in `%LOCALAPPDATA%\cardprint`). It is never included in the build. The app logs to `cardprint.log` in the app data folder, and `CardPrint.exe --self-test report.json` writes a diagnostics report, which shows whether the settings were found but never their values. `CardPrint.exe --version` prints the version.

The same spec builds a macOS app on a Mac, which is useful to test the packaging:

```sh
uv run --group build pyinstaller --noconfirm packaging/cardprint.spec
./dist/CardPrint.app/Contents/MacOS/CardPrint --self-test report.json
```
