Card printing (CardPrint) for Windows
=====================================

Prints TIFF accreditation and volunteer cards on an Evolis card printer, with
names and codes from Fiona Online.

Setup (once per PC)
-------------------
1. Unzip this folder somewhere permanent, e.g. C:\CardPrint. Keep CardPrint.exe
   next to the _internal folder.
2. Install the Evolis printer driver (Evolis Print Center) for your printer
   model from evolis.com, connect the printer and switch it on. The printer
   must show up in Windows' Printers & scanners.
3. Settings: copy ".env.example" to ".env" in this folder (next to
   CardPrint.exe) and fill in the Infisical machine identity:
   INFISICAL_HOST, INFISICAL_UNIVERSAL_AUTH_CLIENT_ID,
   INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET
   and INFISICAL_PROJECT_ID. The app reads the Fiona connection from Infisical.
   Use a machine identity with read-only access; anyone with this file can
   read those secrets.
4. Start CardPrint.exe. The first time, Windows may say "Windows protected your
   PC" because the app is not code-signed: click "More info", then "Run anyway".

Printing
--------
- Search for a person, check the preview and the "Card" row (which pre-printed
  card to load), then press Print card (Ctrl+P).
- Before the first real batch, print one card on spare stock and check that the
  text and QR code land in the white boxes on both sides.
  If a side comes out upside down, add CARDPRINT_ROTATE_FRONT_180=1 or
  CARDPRINT_ROTATE_BACK_180=1 to .env and restart the app.
- Pick "Save to folder" as the printer to test without printing: it saves the
  exact images that would be printed.

Single-sided printer (no flip module): two passes
-------------------------------------------------
The app prints the front, then asks you to turn the card over:
1. Take the card from the output tray.
2. Turn it over so the printed front faces down. Always turn it the same way.
3. Feed it into the printer card by card (manual feed) and press Print back.
If the back fails, put the card back in and press Print back again, or give
up on the card. Only cards with both sides printed count as printed.
On the first test card, check that the back is the right way up. If it is
upside down, add CARDPRINT_ROTATE_BACK_180=1 to .env and restart the app
(CARDPRINT_ROTATE_FRONT_180=1 does the same for the front).
To take the card from the card feeder instead of manual feed, add
CARDPRINT_EVOLIS_MANUAL_INPUT=FEEDER to .env.

If something goes wrong
-----------------------
- The printer status at the top says whether the printer prints
  "double-sided" or is "single-sided only".
- Log file: %LOCALAPPDATA%\cardprint\cardprint.log
- Print history: %LOCALAPPDATA%\cardprint\print-log.jsonl
- Diagnostics: open a Command Prompt in this folder and run
      CardPrint.exe --self-test report.json
  then look at (or send) report.json. It checks the card template, the Evolis
  SDK, the window and whether the settings were found. It never contains the
  secret values.
