#!/usr/bin/env python3
"""
Antropy host launcher (macOS, Python 3.8+, standard library only).

Brings the streaming host up in order, checking each piece first and only
touching what is not already right:

  1. IAC Driver   - is the virtual MIDI port online?            (check only)
  2. Desktop app  - openFrameworks desktop-controller running?
  3. Browser      - auntcolony.com open in relay mode, MIDI out = IAC Driver?
  4. Logic Pro    - running (opens the most recent project if not)?
  5. OBS          - running, capture source locked onto the desktop app,
                    picture not blank, stream live?

Usage:
  ./antropy_launch.py              bring everything up
  ./antropy_launch.py --check      report only, change nothing (exit 1 if anything is off)
  ./antropy_launch.py --no-stream  everything except starting the stream
  ./antropy_launch.py --only obs   run a subset: iac,app,browser,logic,obs

Settings live in config.json next to this file (see config.example.json).
"""
import argparse
import base64
import hashlib
import json
import os
import plistlib
import socket
import struct
import subprocess
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))

DEFAULTS = {
    "site_url": "https://auntcolony.com/",
    "midi_output": "IAC Driver",
    "browser": "Google Chrome",
    # Path to the built openFrameworks app. Empty = search with Spotlight.
    "desktop_app": "",
    "desktop_app_search": "desktop-controller*.app",
    # The app opens two windows; this is the title of the one to capture.
    "desktop_window_title": "Ant MIDI Desktop Controller",
    "logic_app": "Logic Pro",
    # Path to a .logicx project. Empty = most recently used project.
    "logic_project": "",
    "obs": {
        "app": "OBS",
        "launch_args": ["--disable-shutdown-check"],
        "host": "127.0.0.1",
        # port/password are read from OBS's own websocket config when left empty
        "port": 0,
        "password": "",
        # Name of the capture source in OBS. Empty = find it (or create it).
        "capture_input": "",
        # "window": just the app's window; its id changes on every launch, so the
        #   launcher looks it up again each time (the part that used to be manual).
        # "application": the whole display, showing only that app's windows.
        "capture_mode": "window",
        "start_stream": True,
        # Stream overlay (housing + instrument). Empty = leave the scene alone.
        # Set to e.g. "https://auntcolony.com/overlay" and the launcher keeps a
        # browser source with that page on top and fits the capture into its window.
        "overlay_url": "",
        "overlay_input": "Antropy Overlay",
        "overlay_window": [64, 64, 1264, 948],
    },
}

OBS_WS_CONFIG = os.path.expanduser(
    "~/Library/Application Support/obs-studio/plugin_config/obs-websocket/config.json")

# ----------------------------------------------------------------- reporting

class Report:
    def __init__(self):
        self.failed = 0
        self.changed = 0
        self.warned = 0
        self.capture_name = None

    def line(self, tag, step, msg):
        print("  [{:<5}] {:<12} {}".format(tag, step, msg), flush=True)

    def ok(self, step, msg):
        self.line("ok", step, msg)

    def fixed(self, step, msg):
        self.changed += 1
        self.line("fixed", step, msg)

    def todo(self, step, msg):          # --check mode: would change
        self.failed += 1
        self.line("off", step, msg)

    def warn(self, step, msg):
        self.warned += 1
        self.line("warn", step, msg)

    def fail(self, step, msg):
        self.failed += 1
        self.line("FAIL", step, msg)


def run(cmd, timeout=20):
    """Run a command, return (returncode, stdout)."""
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=timeout, universal_newlines=True)
        return p.returncode, p.stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def osascript(script, timeout=20):
    return run(["osascript", "-e", script], timeout)


def is_running(pattern):
    """True if a process whose command line matches `pattern` exists."""
    code, _ = run(["pgrep", "-f", pattern])
    return code == 0


def wait_for(fn, seconds, every=0.5):
    end = time.time() + seconds
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(every)
    return fn()


def load_config():
    cfg = json.loads(json.dumps(DEFAULTS))
    path = os.path.join(HERE, "config.json")
    if os.path.exists(path):
        with open(path) as f:
            user = json.load(f)
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    return cfg

# ----------------------------------------------------------------- 1. IAC

def midi_destinations():
    """Names of CoreMIDI destinations (what a browser lists as MIDI outputs)."""
    import ctypes
    cm = ctypes.CDLL("/System/Library/Frameworks/CoreMIDI.framework/CoreMIDI")
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    cm.MIDIGetNumberOfDestinations.restype = ctypes.c_ulong
    cm.MIDIGetDestination.restype = ctypes.c_uint32
    cm.MIDIGetDestination.argtypes = [ctypes.c_ulong]
    cm.MIDIObjectGetStringProperty.restype = ctypes.c_int32
    cm.MIDIObjectGetStringProperty.argtypes = [
        ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFStringGetCString.argtypes = [
        ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    prop = ctypes.c_void_p.in_dll(cm, "kMIDIPropertyDisplayName")
    names = []
    for i in range(cm.MIDIGetNumberOfDestinations()):
        ref = ctypes.c_void_p()
        if cm.MIDIObjectGetStringProperty(cm.MIDIGetDestination(i), prop, ctypes.byref(ref)) == 0:
            buf = ctypes.create_string_buffer(512)
            if cf.CFStringGetCString(ref, buf, 512, 0x08000100):  # UTF-8
                names.append(buf.value.decode("utf-8", "replace"))
            cf.CFRelease(ref)
    return names


def step_iac(cfg, rep, check):
    want = cfg["midi_output"]
    try:
        names = midi_destinations()
    except Exception as e:  # ctypes/CoreMIDI trouble should never stop the launch
        rep.warn("iac", "could not query CoreMIDI ({}); the browser step will still verify".format(e))
        return
    hit = [n for n in names if want.lower() in n.lower()]
    if hit:
        rep.ok("iac", "online: " + ", ".join(hit))
    else:
        rep.fail("iac", "no MIDI output matching '{}' (found: {}). Open Audio MIDI Setup > "
                 "Window > Show MIDI Studio > IAC Driver and tick 'Device is online'."
                 .format(want, ", ".join(names) or "none"))

# ----------------------------------------------------------------- 2. desktop app

def find_desktop_app(cfg):
    path = os.path.expanduser(cfg["desktop_app"])
    if path:
        return path if os.path.isdir(path) else None
    code, out = run(["mdfind", "kMDItemFSName == '{}'c".format(cfg["desktop_app_search"])])
    apps = [p for p in out.splitlines()
            if p.endswith(".app") and os.path.isdir(p) and "/.Trash/" not in p]
    if not apps:
        return None
    return max(apps, key=lambda p: os.path.getmtime(p))  # newest build wins


def app_info(path):
    """(bundle id, executable name) from an .app bundle."""
    try:
        with open(os.path.join(path, "Contents", "Info.plist"), "rb") as f:
            info = plistlib.load(f)
        return info.get("CFBundleIdentifier", ""), info.get("CFBundleExecutable", "")
    except Exception:
        return "", os.path.basename(path)[:-4]


def step_app(cfg, rep, check):
    """Returns {'path','bundle_id','name'} for the OBS step, or None."""
    path = find_desktop_app(cfg)
    if not path:
        rep.fail("app", "desktop app not found. Set \"desktop_app\" in config.json to the built "
                 ".app (e.g. .../desktop-controller/bin/desktop-controllerDebug.app).")
        return None
    bundle_id, exe = app_info(path)
    app = {"path": path, "bundle_id": bundle_id, "name": exe or os.path.basename(path)[:-4]}
    pattern = os.path.basename(path) + "/Contents/MacOS/"
    if is_running(pattern):
        rep.ok("app", "running: " + os.path.basename(path))
        return app
    if check:
        rep.todo("app", "not running: " + path)
        return app
    run(["open", path])
    if wait_for(lambda: is_running(pattern), 20):
        time.sleep(4)  # let it open its window and cameras before OBS looks for it
        rep.fixed("app", "launched " + os.path.basename(path))
    else:
        rep.fail("app", "launched but no process appeared: " + path)
    return app

# ----------------------------------------------------------------- 3. browser

def site_host(url):
    return url.split("//", 1)[-1].split("/", 1)[0].replace("www.", "")


def target_url(cfg):
    from urllib.parse import quote
    base = cfg["site_url"].split("?")[0]
    return "{}?relay=true&midi={}".format(base, quote(cfg["midi_output"]))


def browser_tabs(browser):
    """[(window index, tab index, url, title)] for a Chromium-family browser."""
    script = '''
    set out to ""
    -- inside a Chromium tell block `tab` means the browser's tab class, not a tab character
    set TB to ASCII character 9
    tell application "%s"
      set wi to 0
      repeat with w in windows
        set wi to wi + 1
        set ti to 0
        repeat with t in tabs of w
          set ti to ti + 1
          set out to out & wi & TB & ti & TB & (URL of t) & TB & (title of t) & linefeed
        end repeat
      end repeat
    end tell
    return out''' % browser
    code, out = osascript(script)
    tabs = []
    if code == 0:
        for line in out.splitlines():
            parts = line.split("\t", 3)
            if len(parts) == 4:
                tabs.append((int(parts[0]), int(parts[1]), parts[2], parts[3]))
    return tabs


def step_browser(cfg, rep, check):
    browser, want = cfg["browser"], cfg["midi_output"]
    host, url = site_host(cfg["site_url"]), target_url(cfg)

    def find():
        if not is_running(browser + ".app/Contents/MacOS/"):
            return None
        for t in browser_tabs(browser):
            if host in site_host(t[2]):
                return t
        return None

    def state(t):
        """'good', 'nomidi', 'unknown' (site without status title) or 'norelay'."""
        title = t[3]
        if "MIDI:" not in title:
            return "unknown" if "relay=true" in t[2] else "norelay"
        if "| relay" not in title:
            return "norelay"
        midi = title.split("MIDI:", 1)[1].strip()
        return "good" if want.lower() in midi.lower() else "nomidi"

    tab = find()
    if tab and state(tab) == "good":
        rep.ok("browser", "relay tab open, " + tab[3].split("|")[-1].strip())
        return
    if check:
        rep.todo("browser", "no relay tab" if not tab else
                 "tab open but not in relay mode with '{}' selected ({})".format(want, tab[3]))
        return

    if not tab:
        run(["open", "-a", browser, url])
        action = "opened " + url
    else:
        osascript('tell application "%s" to set URL of tab %d of window %d to "%s"'
                  % (browser, tab[1], tab[0], url))
        action = "reloaded tab as " + url

    def settled():
        t = find()
        return t if t and state(t) in ("good", "nomidi") and "MIDI: none" not in t[3] else None

    tab = wait_for(settled, 20, 1) or find()
    if not tab:
        rep.fail("browser", action + " but could not see the tab. First run? Allow the "
                 "'control {}' prompt (System Settings > Privacy > Automation).".format(browser))
    elif state(tab) == "good":
        rep.fixed("browser", action + "; " + tab[3].split("|")[-1].strip())
    elif state(tab) == "unknown":
        rep.warn("browser", action + ", but this version of the site does not report its MIDI "
                 "output in the tab title - deploy the updated index.html, or pick the output by hand.")
    else:
        rep.fail("browser", action + ", but the page reports '{}'. Is '{}' online, and has "
                 "the site been allowed to use MIDI devices?".format(tab[3], want))

# ----------------------------------------------------------------- 4. Logic

def latest_logic_project():
    code, out = run(["mdfind", "kMDItemFSName == '*.logicx'c"])
    best, best_t = None, ""
    for p in out.splitlines():
        if not os.path.exists(p) or "/.Trash/" in p:
            continue
        _, used = run(["mdls", "-raw", "-name", "kMDItemLastUsedDate", p])
        stamp = used if used and used != "(null)" else time.strftime(
            "%Y-%m-%d %H:%M:%S +0000", time.gmtime(os.path.getmtime(p)))
        if stamp > best_t:
            best, best_t = p, stamp
    return best


def step_logic(cfg, rep, check):
    app = cfg["logic_app"]
    if is_running(app + r".*\.app/Contents/MacOS/"):
        rep.ok("logic", "running")
        return
    project = os.path.expanduser(cfg["logic_project"]) or latest_logic_project()
    if check:
        rep.todo("logic", "not running (would open {})".format(project or "with no project"))
        return
    cmd = ["open", "-a", app] + ([project] if project else [])
    code, out = run(cmd)
    if code != 0:
        rep.fail("logic", "could not open {}: {}".format(app, out))
    elif project:
        rep.fixed("logic", "opened " + os.path.basename(project))
    else:
        rep.warn("logic", "opened without a project - set \"logic_project\" in config.json")

# ----------------------------------------------------------------- 5. OBS

class WSError(Exception):
    pass


class ObsSocket:
    """Minimal obs-websocket v5 client (RFC 6455 text frames over a plain socket)."""

    def __init__(self, host, port, password="", timeout=8):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.buf = b""
        self.n = 0
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((
            "GET / HTTP/1.1\r\nHost: {}:{}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            "Sec-WebSocket-Key: {}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).format(host, port, key).encode())
        while b"\r\n\r\n" not in self.buf:
            self._fill()
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise WSError("websocket handshake refused")
        hello = self._recv_json()
        ident = {"rpcVersion": 1, "eventSubscriptions": 0}
        auth = hello.get("d", {}).get("authentication")
        if auth:
            if not password:
                raise WSError("OBS websocket wants a password and none was found")
            secret = base64.b64encode(hashlib.sha256(
                (password + auth["salt"]).encode()).digest()).decode()
            ident["authentication"] = base64.b64encode(hashlib.sha256(
                (secret + auth["challenge"]).encode()).digest()).decode()
        self._send_json({"op": 1, "d": ident})
        if self._recv_json().get("op") != 2:
            raise WSError("OBS websocket rejected the login (wrong password?)")

    def _fill(self):
        chunk = self.sock.recv(65536)
        if not chunk:
            raise WSError("OBS closed the connection (wrong password?)")
        self.buf += chunk

    def _take(self, n):
        while len(self.buf) < n:
            self._fill()
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send_frame(self, opcode, payload):
        mask = os.urandom(4)
        n = len(payload)
        if n < 126:
            head = struct.pack("!BB", 0x80 | opcode, 0x80 | n)
        elif n < 65536:
            head = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, n)
        else:
            head = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, n)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def _send_json(self, obj):
        self._send_frame(0x1, json.dumps(obj).encode())

    def _recv_json(self):
        message = b""
        while True:
            b1, b2 = struct.unpack("!BB", self._take(2))
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._take(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._take(8))[0]
            mask = self._take(4) if b2 & 0x80 else None
            data = self._take(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            op = b1 & 0x0F
            if op == 0x9:               # ping
                self._send_frame(0xA, data)
            elif op == 0x8:
                raise WSError("OBS closed the connection")
            elif op in (0x0, 0x1, 0x2):
                message += data
                if b1 & 0x80:
                    return json.loads(message.decode())

    def call(self, request, **data):
        """Send a request; return responseData. Raises WSError on failure."""
        self.n += 1
        rid = "r{}".format(self.n)
        self._send_json({"op": 6, "d": {"requestType": request, "requestId": rid,
                                        "requestData": data}})
        while True:
            msg = self._recv_json()
            if msg.get("op") == 7 and msg["d"].get("requestId") == rid:
                status = msg["d"]["requestStatus"]
                if not status.get("result"):
                    raise WSError("{}: {}".format(request, status.get("comment") or status.get("code")))
                return msg["d"].get("responseData") or {}

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def png_brightness(png):
    """(max, spread) of 8-bit luma over a small non-interlaced PNG; None if unreadable."""
    try:
        if png[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        pos, idat, w = 8, b"", 0
        while pos < len(png):
            n, kind = struct.unpack("!I4s", png[pos:pos + 8])
            body = png[pos + 8:pos + 8 + n]
            if kind == b"IHDR":
                w, h, depth, ctype, _, _, interlace = struct.unpack("!IIBBBBB", body)
                if depth != 8 or interlace or ctype not in (0, 2, 4, 6):
                    return None
                bpp = {0: 1, 2: 3, 4: 2, 6: 4}[ctype]
            elif kind == b"IDAT":
                idat += body
            pos += n + 12
        raw = zlib.decompress(idat)
        stride = w * bpp
        prev = bytearray(stride)
        lo, hi = 255, 0
        for y in range(h):
            f = raw[y * (stride + 1)]
            row = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                if f == 1:
                    row[i] = (row[i] + a) & 255
                elif f == 2:
                    row[i] = (row[i] + b) & 255
                elif f == 3:
                    row[i] = (row[i] + ((a + b) >> 1)) & 255
                elif f == 4:
                    p = a + b - c
                    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                    row[i] = (row[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
            for x in range(0, stride, bpp):
                px = row[x:x + bpp]
                alpha = px[-1] if bpp in (2, 4) else 255
                luma = (px[0] if bpp < 3 else (px[0] * 3 + px[1] * 6 + px[2]) // 10) * alpha // 255
                lo, hi = min(lo, luma), max(hi, luma)
            prev = row
        return hi, hi - lo
    except Exception:
        return None


def capture_has_picture(obs, name):
    """True / False / None (could not tell) - is the source producing a non-blank image?"""
    try:
        shot = obs.call("GetSourceScreenshot", sourceName=name, imageFormat="png",
                        imageWidth=96, imageHeight=54)
    except WSError:
        return False        # a source with no frame has no size and cannot be screenshotted
    data = shot.get("imageData", "")
    stats = png_brightness(base64.b64decode(data.split(",", 1)[-1]))
    if stats is None:
        return None
    return stats[0] > 12 and stats[1] > 6


CAPTURE_KINDS = ("screen_capture", "window_capture")


def pick_capture_input(obs, cfg, app):
    """Name of the capture source to manage, (name, 'created') if made, or raises WSError."""
    wanted = cfg["obs"]["capture_input"]
    inputs = [i for i in obs.call("GetInputList").get("inputs", [])
              if (i.get("unversionedInputKind") or i.get("inputKind")) in CAPTURE_KINDS]
    names = [i["inputName"] for i in inputs]
    if wanted:
        if wanted in names:
            return wanted, False
        raise WSError("capture source '{}' not found (capture sources: {})".format(
            wanted, ", ".join(names) or "none"))
    if len(names) == 1:
        return names[0], False
    if len(names) > 1:
        for n in names:   # prefer one already pointed at our app
            s = obs.call("GetInputSettings", inputName=n).get("inputSettings", {})
            blob = json.dumps(s).lower()
            if (app["bundle_id"] and app["bundle_id"].lower() in blob) or app["name"].lower() in blob:
                return n, False
        raise WSError("several capture sources ({}); set obs.capture_input in config.json"
                      .format(", ".join(names)))
    return None, True


def desired_capture_settings(obs, name, cfg, app, check=False):
    """Settings that point the source `name` at the desktop app, from OBS's own live lists."""
    kind = obs.call("GetInputSettings", inputName=name).get("inputKind", "")

    def items(prop):
        try:
            return obs.call("GetInputPropertiesListPropertyItems", inputName=name,
                            propertyName=prop).get("propertyItems", [])
        except WSError:
            return []

    def match(found, needles):
        for needle in [n.lower() for n in needles if n]:
            for it in found:
                if needle == str(it.get("itemValue", "")).lower():
                    return it
            for it in found:
                if needle in str(it.get("itemName", "")).lower():
                    return it
        return None

    needles = [app["bundle_id"], app["name"], os.path.basename(app["path"])[:-4]]
    sck = kind.startswith("screen_capture")
    if sck and cfg["obs"]["capture_mode"] == "application":
        it = match(items("application"), needles)
        if it:
            return {"type": 2, "application": it["itemValue"]}, "application " + it["itemName"]
    def window():
        found = items("window")
        title = cfg.get("desktop_window_title", "").lower()
        titled = [w for w in found if title and title in str(w.get("itemName", "")).lower()]
        return match(titled, needles) or (titled[0] if titled else match(found, needles))

    it = window()
    if not it and not check:
        # openFrameworks windows often have no title, and OBS hides untitled windows by default
        obs.call("SetInputSettings", inputName=name, overlay=True,
                 inputSettings={"show_empty_names": True})
        time.sleep(0.5)
        it = window()
    if it:
        s = {"window": it["itemValue"]}
        if sck:
            s["type"] = 1
        return s, "window " + it["itemName"].strip()
    return None, None


def obs_ws_settings(cfg):
    port, password = cfg["obs"]["port"], cfg["obs"]["password"] or os.environ.get("OBS_WS_PASSWORD", "")
    enabled = None
    try:
        with open(OBS_WS_CONFIG) as f:
            ws = json.load(f)
        enabled = ws.get("server_enabled")
        port = port or ws.get("server_port", 4455)
        if not password and ws.get("auth_required", True):
            password = ws.get("server_password", "")
    except (OSError, ValueError):
        pass
    return port or 4455, password, enabled


def ensure_capture(obs, cfg, rep, check, app):
    """Make the capture source show the desktop app. Returns True when the picture is good."""
    name, create = pick_capture_input(obs, cfg, app)
    rep.capture_name = name
    if create:
        if check:
            rep.todo("obs capture", "no capture source exists yet")
            return False
        scene = obs.call("GetCurrentProgramScene")
        scene = scene.get("sceneName") or scene.get("currentProgramSceneName")
        name = rep.capture_name = "Antropy Controller"
        obs.call("CreateInput", sceneName=scene, inputName=name, inputKind="screen_capture",
                 inputSettings={}, sceneItemEnabled=True)
        rep.fixed("obs capture", "created source '{}' in scene '{}'".format(name, scene))

    want, label = desired_capture_settings(obs, name, cfg, app, check)
    if not want:
        rep.fail("obs capture", "'{}': OBS does not list the desktop app ({}) as capturable - "
                 "is its window open, and does OBS have Screen Recording permission?{}"
                 .format(name, app["name"], " (An untitled window stays hidden from OBS's list "
                         "until a normal run switches on 'show windows with empty names'.)" if check else ""))
        return False
    current = obs.call("GetInputSettings", inputName=name).get("inputSettings", {})
    matches = all(current.get(k) == v for k, v in want.items())
    picture = capture_has_picture(obs, name) if matches else False

    if matches and picture is not False:
        rep.ok("obs capture", "'{}' on {}{}".format(
            name, label, "" if picture else " (could not read a test frame)"))
        return True
    if check:
        rep.todo("obs capture", "'{}' is {} (should be: {})".format(
            name, "blank" if matches else "pointed elsewhere", label))
        return False

    obs.call("SetInputSettings", inputName=name, inputSettings=want, overlay=True)
    picture = wait_for(lambda: capture_has_picture(obs, name) is not False, 6, 1)
    if not picture:
        try:    # OBS's own "Restart capture" button, offered when a capture has died
            obs.call("PressInputPropertiesButton", inputName=name, propertyName="reactivate_capture")
            picture = wait_for(lambda: capture_has_picture(obs, name) is not False, 4, 1)
        except WSError:
            pass
    if not picture:
        # Same thing you do by hand: drop the selection, then choose it again.
        blank = {k: ("" if isinstance(v, str) else 0) for k, v in want.items() if k != "type"}
        obs.call("SetInputSettings", inputName=name, inputSettings=blank, overlay=True)
        time.sleep(1)
        obs.call("SetInputSettings", inputName=name, inputSettings=want, overlay=True)
        picture = wait_for(lambda: capture_has_picture(obs, name) is not False, 8, 1)
    if picture:
        rep.fixed("obs capture", "'{}' re-pointed at {}".format(name, label))
        return True
    rep.fail("obs capture", "'{}' set to {} but the picture is still blank".format(name, label))
    return False


def ensure_overlay(obs, cfg, rep, check, capture):
    """Keep the overlay browser source on top and the capture fitted into its window."""
    o = cfg["obs"]
    url, name = o["overlay_url"], o["overlay_input"]
    if not url:
        return
    scene = obs.call("GetCurrentProgramScene")
    scene = scene.get("sceneName") or scene.get("currentProgramSceneName")
    items = obs.call("GetSceneItemList", sceneName=scene).get("sceneItems", [])
    by_name = {i["sourceName"]: i for i in items}
    inputs = [i["inputName"] for i in obs.call("GetInputList").get("inputs", [])]
    want = {"url": url, "width": 1920, "height": 1080}
    todo = []

    if name not in inputs:
        todo.append("create browser source '{}'".format(name))
    else:
        cur = obs.call("GetInputSettings", inputName=name).get("inputSettings", {})
        if any(cur.get(k) != v for k, v in want.items()):
            todo.append("point '{}' at {}".format(name, url))
        if name not in by_name:
            todo.append("add '{}' to scene '{}'".format(name, scene))
    top = max([i.get("sceneItemIndex", 0) for i in items] or [0])
    if name in by_name and by_name[name].get("sceneItemIndex") != top:
        todo.append("move '{}' to the top".format(name))

    x, y, w, h = o["overlay_window"]
    fit = {"positionX": x, "positionY": y, "alignment": 5, "boundsType": "OBS_BOUNDS_SCALE_INNER",
           "boundsAlignment": 0, "boundsWidth": w, "boundsHeight": h}
    cap = by_name.get(capture) if capture else None
    if cap:
        t = obs.call("GetSceneItemTransform", sceneName=scene,
                     sceneItemId=cap["sceneItemId"]).get("sceneItemTransform", {})
        same = all((abs(t.get(k, -1) - v) < 0.5) if isinstance(v, (int, float)) else t.get(k) == v
                   for k, v in fit.items())
        if not same:
            todo.append("fit '{}' into the overlay window".format(capture))
    elif capture:
        rep.warn("obs overlay", "'{}' is not in scene '{}', so it was not fitted".format(capture, scene))

    if not todo:
        rep.ok("obs overlay", "'{}' on top, capture fitted".format(name))
        return
    if check:
        rep.todo("obs overlay", "would " + "; ".join(todo))
        return
    if name not in inputs:
        obs.call("CreateInput", sceneName=scene, inputName=name, inputKind="browser_source",
                 inputSettings=want, sceneItemEnabled=True)
    else:
        obs.call("SetInputSettings", inputName=name, inputSettings=want, overlay=True)
        if name not in by_name:
            obs.call("CreateSceneItem", sceneName=scene, sourceName=name, sceneItemEnabled=True)
    items = obs.call("GetSceneItemList", sceneName=scene).get("sceneItems", [])
    mine = [i for i in items if i["sourceName"] == name]
    if mine:
        obs.call("SetSceneItemIndex", sceneName=scene, sceneItemId=mine[0]["sceneItemId"],
                 sceneItemIndex=len(items) - 1)
    if cap:
        obs.call("SetSceneItemTransform", sceneName=scene, sceneItemId=cap["sceneItemId"],
                 sceneItemTransform=fit)
    rep.fixed("obs overlay", "; ".join(todo))


def ensure_stream(obs, cfg, rep, check, picture_ok, no_stream):
    status = obs.call("GetStreamStatus")
    if status.get("outputActive"):
        rep.ok("obs stream", "live" + (" (reconnecting)" if status.get("outputReconnecting") else ""))
        return
    if no_stream or not cfg["obs"]["start_stream"]:
        rep.ok("obs stream", "not live (left off as asked)")
        return
    if check:
        rep.todo("obs stream", "not live")
        return
    if not picture_ok:
        rep.fail("obs stream", "not started - the capture is not right yet")
        return
    obs.call("StartStream")
    live = wait_for(lambda: obs.call("GetStreamStatus").get("outputActive"), 20, 1)
    if live:
        rep.fixed("obs stream", "started")
    else:
        rep.fail("obs stream", "asked OBS to start but it did not go live (check the stream key/service)")


def step_obs(cfg, rep, check, app, no_stream):
    o = cfg["obs"]
    port, password, enabled = obs_ws_settings(cfg)
    if enabled is False:
        rep.fail("obs", "OBS's WebSocket server is off. Turn it on once: OBS > Tools > "
                 "WebSocket Server Settings > Enable WebSocket server.")
        return
    running = is_running(o["app"] + r"\.app/Contents/MacOS/")
    if not running:
        if check:
            rep.todo("obs", "not running")
            return
        run(["open", "-a", o["app"], "--args"] + list(o["launch_args"]))

    def connect():
        try:
            return ObsSocket(o["host"], port, password)
        except (OSError, WSError) as e:
            connect.err = e
            return None
    connect.err = None
    obs = wait_for(connect, 3 if running else 40, 1)
    if not obs:
        rep.fail("obs", "cannot reach OBS on port {} ({}). If OBS is showing a 'did not shut down "
                 "properly' dialog, choose normal mode (safe mode turns WebSockets off); otherwise "
                 "check Tools > WebSocket Server Settings.".format(port, connect.err))
        return
    try:
        if running:
            rep.ok("obs", "running")
        else:
            time.sleep(3)  # scene collection finishes loading just after the socket opens
            rep.fixed("obs", "launched")
        picture_ok = False
        if app:
            try:
                picture_ok = ensure_capture(obs, cfg, rep, check, app)
            except WSError as e:
                rep.fail("obs capture", str(e))
        else:
            rep.fail("obs capture", "skipped - desktop app unknown")
        try:
            ensure_overlay(obs, cfg, rep, check, rep.capture_name)
        except WSError as e:
            rep.fail("obs overlay", str(e))
        ensure_stream(obs, cfg, rep, check, picture_ok, no_stream)
    except WSError as e:
        rep.fail("obs", str(e))
    finally:
        obs.close()

# ----------------------------------------------------------------- main

STEPS = ["iac", "app", "browser", "logic", "obs"]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bring the Antropy streaming host up (check, then fix).")
    ap.add_argument("--check", action="store_true", help="report only; change nothing")
    ap.add_argument("--no-stream", action="store_true", help="do not start the stream")
    ap.add_argument("--only", default="", help="comma list of steps: " + ",".join(STEPS))
    args = ap.parse_args(argv)
    steps = [s.strip() for s in args.only.split(",") if s.strip()] or STEPS
    bad = [s for s in steps if s not in STEPS]
    if bad:
        ap.error("unknown step(s): " + ", ".join(bad))
    if sys.platform != "darwin":
        print("This launcher drives macOS apps; run it on the Mac mini host.")
        return 2

    cfg, rep = load_config(), Report()
    print("Antropy host {}".format("check" if args.check else "launch"))
    app = None
    if "iac" in steps:
        step_iac(cfg, rep, args.check)
    if "app" in steps or "obs" in steps:
        if "app" in steps:
            app = step_app(cfg, rep, args.check)
        else:
            path = find_desktop_app(cfg)
            if path:
                bid, exe = app_info(path)
                app = {"path": path, "bundle_id": bid, "name": exe}
    if "browser" in steps:
        step_browser(cfg, rep, args.check)
    if "logic" in steps:
        step_logic(cfg, rep, args.check)
    if "obs" in steps:
        step_obs(cfg, rep, args.check, app, args.no_stream)

    print("{} - {} changed, {} warning(s), {} problem(s)".format(
        "All good" if not rep.failed else "Needs attention", rep.changed, rep.warned, rep.failed))
    return 1 if rep.failed else 0


if __name__ == "__main__":
    sys.exit(main())
