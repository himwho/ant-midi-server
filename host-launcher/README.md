# Host launcher

Brings the Mac mini streaming host up in one go. Every step checks first and
only acts when something is off, so it is safe to run again at any time.

    ./antropy_launch.py              bring everything up
    ./antropy_launch.py --check      report only, change nothing
    ./antropy_launch.py --no-stream  everything except going live
    ./antropy_launch.py --only obs   a subset of: iac,app,browser,logic,obs

Or double-click `Antropy Launch.command`. Python 3 from the Xcode command-line
tools is enough; there is nothing to install.

| Step | Already right when | Otherwise |
|------|--------------------|-----------|
| iac | a MIDI output matching `midi_output` is online | reports how to switch the IAC Driver on (cannot be scripted) |
| app | the desktop-controller app is running | opens the newest build it can find |
| browser | a Chrome tab on the site says `relay` and `MIDI: IAC Driver…` in its title | opens or reloads the tab as `?relay=true&midi=IAC%20Driver` |
| logic | Logic Pro is running | opens the most recently used `.logicx` project |
| obs | OBS is running | opens it and waits for its WebSocket server |
| obs capture | the capture source points at the app's current window and a test frame is not blank | looks the window up again, re-points the source, restarts the capture if needed |
| obs stream | the stream is live | starts it, but only once the capture has a picture |

## One-time setup on the host

1. OBS > Tools > WebSocket Server Settings > Enable WebSocket server. The
   launcher reads the port and password from OBS's own settings file.
2. First run: macOS asks to let Terminal control Google Chrome. Allow it.
3. Chrome: allow MIDI for auntcolony.com once, and add the site under
   Settings > Performance > "Always keep these sites active" so Memory Saver
   never discards the relay tab.
4. Copy `config.example.json` to `config.json` only if a default is wrong.
   Useful ones: `desktop_app` (path to the built `.app`), `logic_project`,
   `obs.capture_input` (needed when OBS has more than one capture source).

The browser step depends on the `?midi=` parameter and the status in the tab
title, both added to `index.html` alongside this tool. Until that version of
the site is deployed the launcher still opens the relay tab and warns that it
cannot confirm the MIDI output.

## Stream overlay

Set `"overlay_url": "https://auntcolony.com/overlay"` under `obs` in
`config.json` and the launcher also keeps the overlay in place: a 1920 x 1080
browser source named `Antropy Overlay` on top of the scene, and the capture
scaled into the overlay's window (1264 x 948 at 64, 64). Left empty, the
launcher never touches the scene layout. To do it by hand instead: add a
Browser source with that URL at 1920 x 1080 above the capture.

`/overlay?demo=1` plays made-up notes (and says so on screen) for lining
things up when the colony is quiet.

## Capture modes

`"capture_mode": "window"` (default) captures only the app's window. macOS
gives the window a new id every launch, which is why the source had to be
re-picked by hand; the launcher asks OBS for the current list and re-points
it. `"application"` captures the whole display with only that app visible. It
never needs re-pointing but is framed by the display, not the window.

## Tested how

`test_obs_mock.py` runs the OBS logic against a fake obs-websocket server
(handshake, password, check/fix/skip paths, blank-frame detection, overlay placement). The
macOS-facing parts (CoreMIDI, AppleScript, `open`, real OBS) have not been run
on the host yet. Start with `--check`.
