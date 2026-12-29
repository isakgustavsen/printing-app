Card printing (CardPrint) for macOS
===================================

Prints TIFF accreditation and volunteer cards on an Evolis card printer, with
names and codes from Fiona Online.

Needs macOS 15 (Sequoia) or newer. Use the right download for your Mac
(Apple menu > About This Mac, "Chip" or "Processor"):
- CardPrint-...-macos-arm64.zip: Apple silicon (M1, M2, M3, ...)
- CardPrint-...-macos-x64.zip: Intel

Printing from a Mac needs the Evolis driver for macOS, and it has not worked on
every Mac. Test your printer well before you need it. Without the driver you can
still search, preview cards and use "Save to folder". Printing is best done from
Windows.

Setup (once per Mac)
--------------------
1. Move CardPrint.app to the Applications folder.
2. To print: install the Evolis printer driver for macOS for your printer model
   from evolis.com, connect the printer and switch it on. The printer must show
   up in System Settings > Printers & Scanners.
3. Open CardPrint. It is not signed by Apple, so macOS blocks it the first time.
   Close the message, go to System Settings > Privacy & Security, scroll down
   and click "Open Anyway" next to the message about CardPrint.
4. The app asks for a setup code. Paste the code you were given for this Mac
   and press Connect. The app checks the connection and keeps the code in your
   Keychain. Treat the code like a password and do not reuse it on another
   computer. To enter a new code later, choose Settings > Fiona connection in
   the menu bar.

After an update, macOS may block the app again (repeat step 3) and ask whether
CardPrint may use the "cardprint" item in your Keychain. Enter your Mac password
and click "Always Allow".

Printing
--------
- Search for a person, check the preview and the "Card" row (which pre-printed
  card to load), then press Print card (Cmd+P).
- Before the first real batch, print one card on spare stock and check that the
  text and QR code land in the white boxes on both sides. If a side comes out
  upside down, change it in Settings > Printer options.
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
  It checks the card template, the Evolis SDK, the window, the credential store
  and whether the settings were found. It never contains the secret values.
