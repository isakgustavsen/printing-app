# Card printing for Fiona (Chrome extension)

Adds a **Print card** button to accreditations in Fiona Online (`tiff.fiona-app.com`). It opens Chrome's print dialog with both sides of the card ready. There is no app, server or key: it uses the operator's own Fiona login. The only thing it changes in Fiona is the "Badge printed" box (see below).

The button also names the pre-printed card to load, e.g. **Print card | Industry**. If Fiona's data cannot be fetched, it changes to **Try again** and says why.

## What is printed

| | From |
|---|---|
| Name, title, company, QR code | the *Badges* section as shown on the page, including edits Fiona has not saved yet |
| Badge code | the accreditation's badge: an approved one first |

It asks before printing if the card has been printed before, if the badge is missing, not approved or revoked, if there is no card for the badge type, or if the QR code or badge code is missing.

## "Badge printed"

When the print dialog closes, the extension asks **Did the card print correctly?**, because Chrome does not tell it whether the card was printed or the dialog was cancelled. **OK** checks "Badge printed" in the accreditation's status list, under the name of whoever is logged in, and reads it back to make sure it was saved. If it was not, a message by the button says so.

- The next print of the same card warns that it has been printed before, by whom and when. A reprint leaves the box as it is.
- Fiona's own status bar shows the change after the page is reloaded.
- The box is found by fixed IDs (`STATUS_LIST` and `BADGE_PRINTED` in `content.js`). The calls are Fiona's internal, undocumented API, so an update to Fiona could break them. Printing still works then.

The card layout (`card.js`) is the desktop app's TIFF 2027 template. Text and QR code are vector graphics in pure black.

## Installing

**To try it:** open `chrome://extensions`, turn on **Developer mode**, choose **Load unpacked** and pick this folder. Reload Fiona.

**Locked-down Windows computers** often block Developer mode. Publish the extension as *unlisted* in the Chrome Web Store instead, and install it from its link. If IT also blocks store extensions, they must allow its ID (`ExtensionInstallAllowlist`) or install it for everyone (`ExtensionInstallForcelist`). `chrome://policy` shows what applies to a computer. For the store, zip the folder and raise `version` in `manifest.json` for each update:

```sh
cd extension && zip -r ../CardPrint-extension.zip . -x README.md '.*'
```

The computer also needs the **Evolis printer driver**, which IT usually has to install.

## Setting up a printer

1. In Windows' printer preferences for the Evolis printer, choose the ribbon and, on a printer that has it, double-sided printing. Print black with the black (K) panel.
2. Print a card on spare stock. In Chrome's dialog, choose the Evolis printer and leave **Scale** at 100 (Default). Chrome remembers the choices.
3. In the extension's options (`chrome://extensions` > Details > Extension options), per computer:
   - **The printer prints one side at a time:** for printers without the flip module. Prints the front, asks you to turn the card over, then prints the back.
   - **Turn the front / back upside down:** if a side lands the wrong way round on the card.

## Development

`uv run pytest tests/test_extension.py` compares the QR codes with segno, and the boxes and badge types with the desktop app's template.
