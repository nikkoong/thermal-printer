# Thermal / Agent Printer

A local bridge between a coding agent and a tiny Bluetooth thermal printer.

It gives you three things:

- **A web UI** for composing and previewing receipts, notes, stickers, QR codes, and images.
- **A CLI + HTTP API** for automation and other agents.
- **An OpenCode plugin** so the agent can print physical notes with a tool call.

The primary target is the **MXW01** mini thermal printer (sold as a “cat printer” and used with
the **Fun Print** app), which exposes a vendor BLE service and a small binary command protocol.
The same tooling also supports the common **DP-L1S / LuckPrinter** family as a fallback, plus a
plain ESC/POS serial path and a mock printer for development.

```
┌────────────────────┐       HTTP        ┌──────────────────────┐       BLE        ┌──────────────┐
│ OpenCode / CLI /   │ ────────────────► │ thermal serve        │ ───────────────► │ 57 mm printer│
│ browser / curl     │  127.0.0.1:8787   │ render + BLE driver  │  ae30/ae01/ae03  │ 384 px, 1-bit│
└────────────────────┘                   └──────────────────────┘                  └──────────────┘
```

## The Mac app

1. Double-click **Install Thermal.command** in this folder.
2. Allow Bluetooth when Thermal asks, and press the button on your printer to wake it.

That's the whole setup. If there is one printer nearby, Thermal connects to it by itself. From then
on, open **Thermal** from Applications or Spotlight. To update, get the latest version of this folder
and double-click the installer again.

The installer builds the app on your Mac, which needs macOS 13 or later and Apple's free command line
tools. It offers to install those, and [`uv`](https://docs.astral.sh/uv/), if they are missing. If
macOS blocks the installer because you downloaded this folder as a ZIP, choose **Open Anyway** in
System Settings → Privacy & Security.

Closing the window leaves Thermal in the menu bar, so your phone can still print. Its menu can
**Print Clipboard** and **Open at Login**. You can also:

- Select text in any app and choose **Services → Print with Thermal** from the right-click menu. (If
  it's missing, turn it on in System Settings → Keyboard → Keyboard Shortcuts → Services.)
- Drop a picture or text file on the Thermal icon.

If something goes wrong, look in `~/Library/Logs/Thermal.log`. To uninstall, delete Thermal from
Applications and `~/Library/Application Support/Thermal`.

### Printing

- **You don't have to connect first.** Print, and the job waits up to 15 minutes for the printer to
  wake up, get paper, or cool down. Nothing that has started printing is ever retried, so you won't
  get duplicates. Waiting prints are lost if Thermal quits.
- **Gallery** has ready-made prints: lists, planners, a habit tracker, Wi-Fi cards, sudoku, mazes,
  labels, and thank-you notes.
- **Recent Prints** can print again, edit, save, or delete anything you've printed. That includes
  Wi-Fi cards, so delete those if the password shouldn't be kept.
- Text settings are shared between your computer and phone.

## Quick start from Terminal

This is the route for Linux, development, and agents.

Requirements: macOS/Linux, Bluetooth, [`uv`](https://docs.astral.sh/uv/), and Python 3.11–3.13.

```sh
uv sync
```

### 1. Connect the printer

Turn the printer on, wake it with its button, and force-quit **Fun Print** on your phone. These
printers accept one BLE connection at a time.

```sh
uv run thermal scan
uv run thermal connect --name MXW01 --protocol mxw01
```

`thermal scan` should list `* MXW01`. `thermal connect` saves the name and protocol to
`~/.config/thermal-printer/config.json` and prints the model, firmware, battery, and paper
status. Run it before starting the daemon, since it opens its own BLE connection; if the web app
is already running, use its **Connect** button instead. Once saved, every command below uses the
MXW01 automatically. See [Connecting the printer](#connecting-the-printer) for details and
fallback models.

### 2. Print from the CLI

```sh
uv run thermal print "Hello from my laptop" --title "HELLO"
```

More examples:

```sh
uv run thermal print --style task --title "TODAY" \
  "[x] connect printer
[ ] print a note"

uv run thermal print "Scan for logs" --qr "https://example.com/logs"
uv run thermal print "Hello" --dry-run     # preview only, no paper
```

If the local daemon is running, `thermal print` uses it; otherwise it connects directly. See
[Printing from the CLI](#printing-from-the-cli) for styles, images, receipts, and more.

### 3. Open the web app

```sh
uv run thermal serve --open
```

This starts the local daemon and opens <http://127.0.0.1:8787>. If it is already running, just
open that URL. Click the printer status at the top, choose **Search for Printers**, connect to
`MXW01`, then write something and click **Print**.

### 4. Print from your phone

Click the phone icon in the web app, turn on **Phone Access**, and scan the code with your phone.
See [Printing from your phone](#printing-from-your-phone).

### If the printer disconnects

The printer drops the BLE connection when it sleeps or when the phone app takes it over.

1. Press the printer's power/feed button to wake it.
2. Force-quit **Fun Print**, and turn off phone Bluetooth if it keeps reconnecting.
3. Reconnect:
   - **Web app:** just print again, or click the printer status and choose **Connect**.
   - **CLI:** just print again — the daemon reconnects automatically before printing:
     ```sh
     uv run thermal print "Back online" --title "RECONNECTED"
     ```
   - **Stuck daemon:** restart it, then it auto-connects on startup:
     ```sh
     pkill -f "thermal serve" || true
     uv run thermal serve --open
     ```
4. Confirm with `uv run thermal status`; it should say `standby` and show the battery.

> If `thermal scan` does not list `MXW01`, the printer is asleep, still connected to the phone,
> or out of range. Wake it, force-quit the phone app, and scan again.

## Printing from the CLI

```sh
# A simple note
uv run thermal print "The build is green." --title "BUILD COMPLETE"

# Markdown-lite: headings, bullets, checkboxes, quotes, code, bold, italic
uv run thermal print --title "TODAY" --style task \
  "[x] review the diff
[ ] fix the flaky test
[ ] take a walk"

# A receipt with right-aligned amounts (two or more spaces separate columns)
uv run thermal print --style receipt --title "AGENT RECEIPT" \
  "feature work        1
tests               12
bugs introduced      0"

# A big sticker
uv run thermal print --style sticker "SHIP
IT"

# QR code + image
uv run thermal print "Scan for the deploy logs" --qr "https://example.com/logs"
uv run thermal print "Latest screenshot" --image ./screenshot.png

# See the exact bitmap without touching the printer
uv run thermal print "Hello" --dry-run
uv run thermal preview "Hello" --out preview.png
```

`thermal print` uses the local daemon if it is running; otherwise it connects directly. Use
`--no-daemon` to force a direct connection.

## Connecting the printer

1. Turn the printer on. It usually prints a small “ready” receipt.
2. **Disconnect the phone app** (“Fun Print”, “Luck Jingle”, etc.). These printers usually accept
   only one BLE connection at a time. On iOS/Android, also force-quit the app and turn off phone
   Bluetooth if the printer still does not appear.
3. Do **not** pair it in macOS System Settings. BLE devices do not need OS pairing; the app talks
   to the GATT service directly. A BLE-only printer often never appears in the macOS Bluetooth
   menu, which is normal.
4. Run `uv run thermal scan --all`. The real printer name is exactly **`MXW01`**; it is marked
   with `*`:

   ```text
   Scanning BLE for 8s...
   * MXW01   6D717764-D3E3-2239-C52D-42759E25147F   -55 dBm
       services: 0000af30-0000-1000-8000-00805f9b34fb
   ```

   The long identifier is a macOS CoreBluetooth UUID, not a MAC address; it is machine-specific
   and may change, so prefer the name. The advertised `af30` service is not the command service;
   the actual GATT service is `ae30` (see [`PROTOCOL.md`](./PROTOCOL.md)).
5. Connect and save it by name, forcing the MXW01 protocol if you want to skip auto-detection:

   ```sh
   uv run thermal connect --name MXW01 --protocol mxw01
   ```

   This writes `device_name: "MXW01"` and `protocol: "mxw01"` to the config. From then on,
   `thermal print`, `thermal status`, the web UI, and the agent plugin use it automatically. The
   relevant part of the saved config looks like:

   ```json
   {
     "transport": "ble",
     "protocol": "mxw01",
     "device_name": "MXW01",
     "width_px": 384
   }
   ```

   `transport: "auto"` and `protocol: "auto"` also work; with `device_name: "MXW01"` the driver
   selects the MXW01 implementation by name, and as a final fallback it identifies the protocol
   from the GATT table after connecting.
6. Run `uv run thermal doctor` to see the GATT services and query the model/battery/status. With
   `protocol` set to `auto` (the default), the driver identifies MXW01 vs LuckPrinter from the GATT
   layout automatically.

The DP-L1S fallback family is usually named `C&Co 3128_BLE`, `DP-L1S`, or another rebadged name.
It is dual-mode: use the BLE identity ending in `_BLE`.

On macOS, the first BLE scan triggers a Bluetooth permission prompt. Grant it to the terminal app
or OpenCode. If you deny it, reset it under **System Settings → Privacy & Security → Bluetooth** or
with `tccutil reset Bluetooth`.

### Verified MXW01 behavior

The implementation was verified against a real MXW01 with these results:

| Check | Result |
| --- | --- |
| Advertised name | `MXW01` |
| Firmware (`B1`) | `1.9.3.1.1` |
| Status (`A1`) | `standby`, battery 90%, 20–21 °C, `ok` |
| Print request (`A9`) | accepted |
| Print complete (`AA`) | received (`acked: true`) |
| Typical short note | 384 px wide, 128–218 px tall, ~8–10 s over BLE |

The printer name is the stable identifier. The CoreBluetooth UUID shown by `thermal scan` is
specific to the scanning Mac and should not be copied into documentation or committed config.

### About the USB-C port

On this class of printer the USB-C port is almost always **charging only**; the product listings
describe the hardware interface as Bluetooth. To check yours:

```sh
uv run thermal usb-probe
```

Then plug in the printer and run it again. If a new USB/serial device appears, there is a chance
the port does data. If nothing appears, USB-C is power-only, as expected. The tool includes an
ESC/POS-over-serial transport for the rare device that exposes a serial interface:

```sh
uv run thermal config set transport serial
uv run thermal config set serial_port /dev/cu.usbserial-0001
uv run thermal config set baudrate 9600
uv run thermal print "hello over serial"
```

## Agent integration (OpenCode)

The plugin lives at `.opencode/plugins/thermal/index.ts` and is loaded automatically when this
project is opened in OpenCode. A companion skill at
`.opencode/skills/thermal-printer/SKILL.md` gives the agent formatting and safety guidance. The
plugin registers two tools:

- **`print`** — render and print a note. Supports `title`, `style`, `footer`, `qr`, `image_path`,
  `copies`, `darkness`, `feed_dots`, `label_mode`, and `dry_run`.
- **`status`** — check connection, battery, paper/cover, and model.

Ask your agent things like:

> Print a receipt of what you changed in this session.

> Make a big sticker that says “SHIP IT”.

> Print this summary as a quote with a QR code to the PR.

The plugin starts the local service lazily with `uv run --project <project> thermal serve` if it
is not already running. Logs go to `.thermal/daemon.log`. To use a different service URL or
disable auto-start, pass plugin options in `opencode.jsonc`:

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "plugins": [
    {
      "package": "./.opencode/plugins/thermal",
      "options": {
        "url": "http://127.0.0.1:8787",
        "autoStart": true
      }
    }
  ]
}
```

> Note: plugins in `.opencode/plugins/` are auto-discovered. Only add the `plugins` entry if you
> want to pass options; adding it does not double-load the plugin.

The same tool is available to any agent that can make HTTP requests:

```sh
curl -s http://127.0.0.1:8787/api/print \
  -H 'Content-Type: application/json' \
  -d '{
    "title": "FROM THE AGENT",
    "message": "**Done.** The tests pass.\n\n- docs updated\n- shipped",
    "style": "note",
    "source": "my-agent"
  }'
```

## Web UI

The UI is served by the same process as the API:

- Live 384 px preview, including QR codes, images, typography, and annotations
- `note`, `receipt`, `quote`, `task`, and `sticker` layouts
- Horizontal or vertical print orientation (rotated along the paper feed)
- Full typography controls: installed fonts, uploaded font files, size, weight,
  alignment, letter spacing, and line spacing
- Markdown-lite inline styles: `**bold**`, `*italic*`, `++underline++`, `~~strike~~`, `` `code` ``
- An annotation mode with pen, lines, arrows, outlined or filled rectangles,
  ellipses, triangles, and text labels — all burned into the printed bitmap
- Darkness and blank-paper controls that are saved for every print, from any device
- Photo smoothing and an optional automatic date
- Bluetooth search and connect, a practice printer, and battery/status readout
- Recent print history with PNG previews

To connect the real MXW01 from the UI:

1. Open <http://127.0.0.1:8787>.
2. Wake the printer and force-quit **Fun Print**.
3. Click the printer status at the top, then **Search for Printers**.
4. Click **Connect** next to `MXW01`.
5. Wait for the status to say **Ready**; the sheet also shows the battery and firmware.
6. Write a short note and click **Print**.

If the scan lists `MXW01` but connecting fails, run
`uv run thermal connect --name MXW01 --protocol mxw01` once from the project directory. That saves
the correct name and protocol for the UI and the agent plugin.

Text is rendered with high-quality system fonts and thresholded for crisp output. On the MXW01,
photos automatically use the printer’s 4-bit grayscale mode (two pixels per byte, 16 tones) for
smoother, less dithered images; turn off **Smooth Shading** in the UI to fall back to 1-bit
dithering. Text next to a photo stays solid black.

### Darkness

**Darkness** runs from 1 to 5, and the default is 3 (Dark). It changes heat and line thickness
together, because heat alone does not make a one-dot-wide line look solid:

| Level | Name | MXW01 heat | Lines |
| --- | --- | --- | --- |
| 1 | Light | 75 | as drawn |
| 2 | Normal | 93 (the old default) | as drawn |
| 3 | Dark | 115 | slightly thicker |
| 4 | Extra Dark | 130 | thicker |
| 5 | Maximum | 150 | thickest |

Other MXW01 drivers warn that heat above 150 can damage the paper, so the scale stops there. If
fine print smudges or the holes in letters fill in, go down a level. The older `density` setting
(0–2) is still accepted by the HTTP API and `THERMAL_DENSITY`; a `density` saved in the config file
is ignored.

## Printing from your phone

The phone sends prints to the computer, and the computer passes them to the printer over Bluetooth.
(iPhone browsers have no Bluetooth access, so the phone cannot drive the printer directly.)

1. In the web app on the computer, click the phone icon and turn on **Phone Access**.
2. On the same Wi-Fi, scan the code with your phone's camera.
3. In Safari, tap **Share → Add to Home Screen** to keep it as an app.

The computer must be awake with Thermal open (or `thermal serve` running). Phone Access stays on across restarts;
`thermal serve --phone` also turns it on. If macOS asks whether to accept incoming connections,
allow it.

Phone Access opens port 8788 on your network. Every request there needs the key in the code;
**Disconnect All Phones** replaces it. Traffic is plain HTTP, so use it only on a network you trust.

You can also print from the iPhone Shortcuts app, the share sheet, or Siri. Add a **Get Contents of
URL** action: method `POST`, URL `http://<your-mac>.local:8788/api/queue`, a header `X-Thermal-Key`
with the key from the pairing link, and a JSON body with a `message` field. Add `saved_style: true` to use
your text settings from the web app.

## Configuration

Config is stored at `~/.config/thermal-printer/config.json`. Inspect or change it with:

```sh
uv run thermal config show
uv run thermal config path
uv run thermal config set darkness 4
uv run thermal config set feed_dots 100
uv run thermal config set label_mode true
```

Useful environment overrides:

| Variable | Meaning |
| --- | --- |
| `THERMAL_DEVICE` | BLE device name (substring match) |
| `THERMAL_ADDRESS` | BLE address/UUID |
| `THERMAL_TRANSPORT` | `auto`, `ble`, `serial`, or `mock` |
| `THERMAL_PROTOCOL` | `auto` (default), `mxw01`, `luck`, or `escpos` |
| `THERMAL_WIDTH` | Print width in pixels (default 384) |
| `THERMAL_DARKNESS` | 1 (light) to 5 (maximum), default 3 |
| `THERMAL_FEED` | Feed dots after a print |
| `THERMAL_API_PORT` | Web/API port (default 8787) |
| `THERMAL_MOCK=1` | Use the mock printer |

## How it works

There are two BLE protocol families behind the same renderer/UI:

**MXW01 / Fun Print** (primary):

| Service | Command write | Notify | Data write |
| --- | --- | --- | --- |
| `0000ae30-...` | `0000ae01-...` | `0000ae02-...` | `0000ae03-...` |

Commands are framed as `22 21 <cmd> 00 <len LE16> <payload> <crc8> FF`. The driver checks status
(`A1`), sets intensity (`A2`), declares the print height (`A9`), streams 1-bit rows to `AE03`
(LSB first, `1` = black), flushes (`AD`), and waits for the `AA` print-complete notification.
See [`PROTOCOL.md`](./PROTOCOL.md) for the full command set.

**DP-L1S / LuckPrinter** (fallback):

| Service | Write | Notify |
| --- | --- | --- |
| `0000ff00-...` | `0000ff02-...` | `0000ff01-...` |

The driver sends a small LuckPrinter preamble (`10 FF F1 03`, twelve null wake bytes), then a
standard ESC/POS `GS v 0` raster image (384 px = 48 bytes per row, MSB first), a feed command,
and a stop command.

With `protocol = "auto"`, the driver connects once, inspects the GATT layout, and switches to the
matching implementation. You can force either one with `thermal config set protocol mxw01` or
`thermal config set protocol luck`. Custom UUIDs can be set with `service_uuid`, `write_uuid`,
`notify_uuid`, and `data_uuid`. If it speaks plain ESC/POS over the same service, set `protocol`
to `escpos`. If it uses a completely different protocol, the rendering/UI layer is still
reusable; add a transport under `src/thermal/transports/`.

## Troubleshooting

**“No likely printer found”**
- Wake the printer (press its button; it may print a status slip).
- Close the phone app and turn off phone Bluetooth if it is holding the connection.
- Run `uv run thermal scan --all` and look for a new device.
- Set `THERMAL_DEVICE` / `THERMAL_ADDRESS` explicitly.

**Connected, but nothing prints**
- Check `thermal status`: paper empty, cover open, low battery, or overheating will block printing.
- Raise **Darkness**; thermal paper can vary.
- Start with a short message and `feed_dots 100`.
- Run `uv run thermal doctor --json` and check the raw model/firmware responses.
- If the printer uses a different protocol, the raster may be ignored. Capture the GATT dump and
  set `protocol` explicitly, or adapt the transport.

**MXW01-specific**
- The printer accepts one BLE connection. Force-quit **Fun Print** and turn off phone Bluetooth
  if a scan or connect fails.
- It does not need to be paired in macOS Bluetooth settings; it may never appear there.
- `thermal status` reports the A1 fields: state, battery %, temperature, and errors such as
  `no paper`, `overheated`, or `low battery`.
- The `AA` notification means the physical print finished. A missing `AA` with a correct-looking
  print usually means the completion notification was dropped; the job still printed.

**Print is garbled or cut off**
- The width should be 384 px for a 48 mm print head. If your model is 576 px, set
  `uv run thermal config set width_px 576`.
- Make sure you are using the correct paper side (the smooth, heat-sensitive side).

**macOS Bluetooth errors**
- Grant Bluetooth permission to the terminal/OpenCode.
- `pkill -f "thermal serve"` and retry if a stale process is holding the device.
- BLE devices can take a few seconds to reappear after a disconnect.

**Linux: `br-connection-profile-unavailable`**
- The DP-L1S is dual-mode. BlueZ may try the classic BR/EDR side first and fail. Set
  `ControllerMode = le` under `[General]` in `/etc/bluetooth/main.conf`, restart Bluetooth, or
  use a dedicated BLE dongle. See the source notes in [`PROTOCOL.md`](./PROTOCOL.md).

## Safety / privacy

The API binds to `127.0.0.1` by default. Requests from any other device need the pairing key (see
[Printing from your phone](#printing-from-your-phone)). Do not expose it to the internet.
Prints are stored as PNG previews, their content, and job metadata under
`~/.local/share/thermal-printer/history/`. Do not ask the agent to print secrets, tokens, or
private user data.

## Development

```sh
uv run pytest
uv run ruff check .
uv run thermal serve --mock --open   # no hardware needed
```

Layout:

```
src/thermal/
  render.py          # markdown-lite -> 1-bit bitmap
  protocol.py        # MXW01 + LuckPrinter + ESC/POS commands
  printer.py         # manager, history, retries
  service.py         # FastAPI + static web UI
  cli.py             # thermal ...
  transports/        # MXW01/Luck BLE, serial, mock
  web/               # no-build HTML/CSS/JS UI
  print_queue.py     # waits for the printer, then prints in order
mac/                 # Thermal.app: Swift window and menu bar around the service
.opencode/plugins/thermal/index.ts
```

## Credits

The MXW01 protocol was implemented from public reverse-engineering work:
[PinThePenguinOne/MXW01_Thermal-Printer-Tool](https://github.com/PinThePenguinOne/MXW01_Thermal-Printer-Tool),
[MaikelChan/CatPrinterBLE](https://github.com/MaikelChan/CatPrinterBLE), and
[clementvp/mxw01-thermal-printer](https://github.com/clementvp/mxw01-thermal-printer). The
LuckPrinter / DP-L1S fallback is based on
[ChiaraCannolee/thermal-pocket-printer-basic](https://github.com/ChiaraCannolee/thermal-pocket-printer-basic)
and the earlier cat-printer work by rbaron. This project is an independent implementation focused
on agent workflows, a local web UI, and OpenCode integration.

## License

MIT. See [LICENSE](./LICENSE).
