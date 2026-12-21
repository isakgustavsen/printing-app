# cardprint

Prints ID cards on Evolis card printers for volunteers and accredited people from Fiona Online.

## Running the app

```sh
uv run cardprint
```

You search for a person by name, check the card preview and press **Print card** (or Ctrl+P / Cmd+P).

- **Printers:** the list shows Evolis printers found by the Evolis SDK. It always includes **Save to folder**, which writes the exact bitmaps that would be printed, so you can test without a printer.
- **Warnings:** the app warns before printing when there is no photo, no QR code, or no approved badge. It asks for confirmation if the person already has a printed card. Every print is recorded in `print-log.jsonl` in the app data folder (`%LOCALAPPDATA%\cardprint` on Windows, `~/Library/Application Support/cardprint` on macOS).

### Card template

The default card is portrait, with:

- a coloured top band showing the event name
- the photo
- the name, organisation and role
- a coloured bottom band with the badge type and QR code

To customise it, create `template.json` in the app data folder, or point `CARDPRINT_TEMPLATE` at a file:

```json
{
  "orientation": "portrait",
  "event_title": "My Festival 2027",
  "background": "artwork/front.png",
  "logo": "artwork/logo.png",
  "default_color": "#1f2937",
  "badge_colors": {"crew": "#e4572e", "press": "#2e86ab", "industry badge": "#2e4a86"},
  "show_qr": true
}
```

Cards are drawn at 300 DPI (648×1016 portrait or 1016×648 landscape) and sent to the printer as 1016×648 BMPs.

### Evolis printer

The Evolis Python SDK is not on PyPI. Get it from Evolis, then either install its `evolis` package into the environment or set `EVOLIS_SDK_PATH` to the folder that contains `evolis/`. Optional settings:

- `CARDPRINT_EVOLIS_OPEN_MODE`: `AUTO` (default), `DIRECT` or `SUPERVISED`
- `CARDPRINT_EVOLIS_RIBBON`: forces a ribbon type, e.g. `YMCKO`. By default it is read from the printer.

## Fiona connection

`cardprint.fiona` reads people from the Fiona Online xAPI ([spec](https://docs.fiona-online.net/xapi/openapi.json)).

- **Name search is local.** The xAPI has no search endpoint, so `PeopleIndex` loads the name lists of all active guestbooks (accreditations) and volunteer editions, then searches them in memory. The search ignores accents, matches word prefixes, tolerates typos, and also accepts a pasted id.
- **Details on id:** `FionaClient.get_card_holder()` calls `/volunteer/{id}` or `/accreditation/{id}` (plus `/accreditation/{id}/badges`). It returns a `CardHolder` with name, organisation, role, badge type, QR code, edition and photo.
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

Give the machine identity read-only (Viewer) access to just the environment and folder the app needs.

## Development

```sh
uv run pytest
```
