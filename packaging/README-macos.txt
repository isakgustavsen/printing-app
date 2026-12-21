Card printing (CardPrint) for macOS
===================================

Needs macOS 14 (Sonoma) or newer. Use the right download for your Mac
(Apple menu > About This Mac, "Chip" or "Processor"):
- CardPrint-...-macos-arm64.zip: Apple silicon (M1, M2, M3, ...)
- CardPrint-...-macos-x64.zip: Intel

Prints TIFF accreditation and volunteer cards on an Evolis card printer, with
names and codes from Fiona Online.

Setup (once per Mac)
--------------------
1. Move CardPrint.app to the Applications folder (or keep this whole folder
   somewhere permanent).
2. Install the Evolis printer driver for macOS for your printer model from
   evolis.com, connect the printer and switch it on. The printer must show up
   in System Settings > Printers & Scanners.
3. Settings: copy ".env.example" to ".env" and fill in the Infisical machine
   identity (INFISICAL_UNIVERSAL_AUTH_CLIENT_ID, INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET
   and INFISICAL_PROJECT_ID). Put .env next to CardPrint.app, or in
   ~/Library/Application Support/cardprint/. Use a machine identity with
   read-only access; anyone with this file can read those secrets.
   (Files starting with a dot are hidden in Finder: press Cmd+Shift+. to show them.)
4. The app is not signed by Apple, so macOS blocks it the first time. Open it
   once, then go to System Settings > Privacy & Security and click
   "Open Anyway" next to the message about CardPrint. Or, in Terminal:
       xattr -dr com.apple.quarantine /Applications/CardPrint.app

Printing
--------
- Search for a person, check the preview and the "Card" row (which pre-printed
  card to load), then press Print card (Cmd+P).
- Before the first real batch, print one card on spare stock and check that the
  text and QR code land in the white boxes on both sides. If a side comes out
  upside down, add CARDPRINT_ROTATE_FRONT_180=1 or CARDPRINT_ROTATE_BACK_180=1
  to .env and restart the app.
- Pick "Save to folder" as the printer to test without printing.
- On a single-sided printer (no flip module) the app prints in two passes: it
  prints the front, then asks you to turn the card over and feed it back in
  card by card, then prints the back.

If something goes wrong
-----------------------
- Log file: ~/Library/Application Support/cardprint/cardprint.log
- Print history: ~/Library/Application Support/cardprint/print-log.jsonl
- Diagnostics, in Terminal:
      /Applications/CardPrint.app/Contents/MacOS/CardPrint --self-test ~/Desktop/report.json
  It checks the card template, the Evolis SDK, the window and whether the
  settings were found. It never contains the secret values.
