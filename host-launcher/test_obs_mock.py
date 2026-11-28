"""Exercise the OBS half of the launcher against a fake obs-websocket v5 server.

Not a substitute for a run against real OBS - it checks the websocket framing,
the password handshake, the PNG reader and the check/fix/skip logic.
Run: python3 test_obs_mock.py
"""
import base64, hashlib, json, os, socket, struct, threading, zlib
import antropy_launch as L

PASSWORD = "hunter2-mock"


def png(w, h, pixel_fn):
    raw = b"".join(b"\x00" + b"".join(bytes(pixel_fn(x, y)) for x in range(w)) for y in range(h))
    def chunk(kind, body):
        return struct.pack("!I", len(body)) + kind + body + struct.pack("!I", zlib.crc32(kind + body))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))

BLANK = png(96, 54, lambda x, y: (0, 0, 0, 255))
LIVE = png(96, 54, lambda x, y: ((x * 5) % 256, (y * 9) % 256, 90, 255))


class FakeObs(threading.Thread):
    """State: one screen_capture input; picture is live only when settings point at the app."""

    def __init__(self, inputs, streaming=False, sticky_blank=False):
        super().__init__(daemon=True)
        self.inputs, self.streaming, self.sticky_blank = inputs, streaming, sticky_blank
        self.log = []
        self.scene, self.transforms, self.kinds = list(inputs), {}, {}
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]

    def good(self, name):
        s = self.inputs[name]
        if self.sticky_blank:           # needs the clear-and-reselect kick
            return s.get("_kicked") and s.get("window") == 4242
        return (s.get("type") == 1 and s.get("window") == 4242) or (s.get("type") == 2 and str(s.get("application","")).endswith("Debug"))

    def handle(self, t, d):
        self.log.append(t)
        if t == "GetInputList":
            return {"inputs": [{"inputName": n, "inputKind": self.kinds.get(n, "screen_capture"),
                                "unversionedInputKind": self.kinds.get(n, "screen_capture")}
                               for n in self.inputs]}
        if t == "GetInputSettings":
            return {"inputSettings": {k: v for k, v in self.inputs[d["inputName"]].items()
                                      if not k.startswith("_")}, "inputKind": "screen_capture"}
        if t == "GetInputPropertiesListPropertyItems":
            if d["propertyName"] == "application":
                return {"propertyItems": [
                    {"itemName": "Logic Pro", "itemValue": "com.apple.logic10", "itemEnabled": True},
                    {"itemName": "desktop-controllerDebug",
                     "itemValue": "cc.openFrameworks.desktop-controllerDebug", "itemEnabled": True}]}
            found = [{"itemName": "[Logic Pro] Untitled - Tracks", "itemValue": 99}]
            if self.inputs[d["inputName"]].get("show_empty_names"):   # untitled OF window
                found.append({"itemName": "[desktop-controllerDebug] Settings", "itemValue": 4241})
                found.append({"itemName": "[desktop-controllerDebug] Ant MIDI Desktop Controller", "itemValue": 4242})
            return {"propertyItems": found}
        if t == "SetInputSettings":
            s = self.inputs[d["inputName"]]
            if d["inputSettings"].get("window") == 0:
                s["_kicked"] = True
            s.update(d["inputSettings"])
            return {}
        if t == "GetSourceScreenshot":
            img = LIVE if self.good(d["sourceName"]) else BLANK
            return {"imageData": "data:image/png;base64," + base64.b64encode(img).decode()}
        if t == "GetCurrentProgramScene":
            return {"sceneName": "Main", "currentProgramSceneName": "Main"}
        if t == "CreateInput":
            self.inputs[d["inputName"]] = dict(d["inputSettings"])
            self.kinds[d["inputName"]] = d["inputKind"]
            self.scene.append(d["inputName"])
            return {}
        if t == "GetSceneItemList":
            return {"sceneItems": [{"sourceName": n, "sceneItemId": i + 1, "sceneItemIndex": i}
                                   for i, n in enumerate(self.scene)]}
        if t == "GetSceneItemTransform":
            return {"sceneItemTransform": dict(self.transforms.get(d["sceneItemId"], {"positionX": 0}))}
        if t == "SetSceneItemTransform":
            self.transforms[d["sceneItemId"]] = d["sceneItemTransform"]
            return {}
        if t == "SetSceneItemIndex":
            n = self.scene.pop(d["sceneItemId"] - 1)
            self.scene.insert(d["sceneItemIndex"], n)
            return {}
        if t == "GetStreamStatus":
            return {"outputActive": self.streaming, "outputReconnecting": False}
        if t == "StartStream":
            self.streaming = True
            return {}
        return None

    def run(self):
        c, _ = self.srv.accept()
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += c.recv(4096)
        c.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n\r\n")
        buf = buf.split(b"\r\n\r\n", 1)[1]

        def send(obj):
            p = json.dumps(obj).encode()
            n = len(p)
            head = (struct.pack("!BB", 0x81, n) if n < 126 else
                    struct.pack("!BBH", 0x81, 126, n) if n < 65536 else struct.pack("!BBQ", 0x81, 127, n))
            c.sendall(head + p)

        def recv():
            nonlocal buf
            def take(n):
                nonlocal buf
                while len(buf) < n:
                    chunk = c.recv(65536)
                    if not chunk:
                        raise EOFError
                    buf += chunk
                out, buf = buf[:n], buf[n:]
                return out
            b1, b2 = struct.unpack("!BB", take(2))
            n = b2 & 0x7F
            if n == 126: n = struct.unpack("!H", take(2))[0]
            elif n == 127: n = struct.unpack("!Q", take(8))[0]
            assert b2 & 0x80, "client frames must be masked"
            m = take(4)
            return json.loads(bytes(b ^ m[i % 4] for i, b in enumerate(take(n))).decode())

        salt, challenge = "c2FsdA==", "Y2hhbGxlbmdl"
        send({"op": 0, "d": {"rpcVersion": 1, "authentication": {"salt": salt, "challenge": challenge}}})
        ident = recv()
        secret = base64.b64encode(hashlib.sha256((PASSWORD + salt).encode()).digest()).decode()
        expect = base64.b64encode(hashlib.sha256((secret + challenge).encode()).digest()).decode()
        if ident["d"].get("authentication") != expect:
            c.close(); return
        send({"op": 2, "d": {"negotiatedRpcVersion": 1}})
        send({"op": 5, "d": {"eventType": "Noise", "eventData": {}}})   # stray event must be ignored
        try:
            while True:
                req = recv()["d"]
                res = self.handle(req["requestType"], req.get("requestData", {}))
                ok = res is not None
                send({"op": 7, "d": {"requestType": req["requestType"], "requestId": req["requestId"],
                                     "requestStatus": {"result": ok, "code": 100 if ok else 204,
                                                       "comment": None if ok else "unknown request"},
                                     "responseData": res}})
        except (EOFError, OSError):
            pass


APP = {"path": "/x/desktop-controllerDebug.app", "name": "desktop-controllerDebug",
       "bundle_id": "cc.openFrameworks.desktop-controllerDebug"}
GOOD = {"type": 1, "window": 4242, "show_empty_names": True}
STALE = {"type": 1, "window": 1717}


def scenario(title, inputs, check=False, no_stream=False, password=PASSWORD, mode="window", **kw):
    srv = FakeObs(inputs, **kw); srv.start()
    cfg, rep = json.loads(json.dumps(L.DEFAULTS)), L.Report()
    cfg["obs"]["capture_mode"] = mode
    print("\n" + title)
    obs = L.ObsSocket("127.0.0.1", srv.port, password)
    ok = L.ensure_capture(obs, cfg, rep, check, APP)
    L.ensure_stream(obs, cfg, rep, check, ok, no_stream)
    obs.close()
    return srv, rep


assert L.png_brightness(BLANK) == (0, 0)
assert L.png_brightness(LIVE)[1] > 100

s, r = scenario("already right -> touch nothing", {"Ant Cam": dict(GOOD)}, streaming=True)
assert r.changed == 0 and r.failed == 0 and "SetInputSettings" not in s.log and "StartStream" not in s.log

s, r = scenario("stale window capture -> re-point, then go live", {"Ant Cam": dict(STALE)})
assert r.changed == 2 and r.failed == 0 and s.streaming and s.inputs["Ant Cam"]["window"] == 4242

s, r = scenario("--check on stale capture -> report, change nothing", {"Ant Cam": dict(STALE)}, check=True)
assert r.failed == 2 and "SetInputSettings" not in s.log and not s.streaming

s, r = scenario("application mode -> whole display, app only", {"Ant Cam": dict(STALE)}, mode="application")
assert s.inputs["Ant Cam"]["type"] == 2 and s.inputs["Ant Cam"]["application"].endswith("Debug")

s, r = scenario("right settings but blank -> clear and reselect", {"Ant Cam": dict(GOOD)}, sticky_blank=True)
assert r.changed == 2 and r.failed == 0 and s.streaming

s, r = scenario("no capture source -> create one", {})
assert "CreateInput" in s.log and r.failed == 0 and s.streaming

s, r = scenario("--no-stream -> fix capture, leave stream off", {"Ant Cam": dict(STALE)}, no_stream=True)
assert r.changed == 1 and not s.streaming

print("\noverlay: create on top and fit the capture, then a second run changes nothing")
srv = FakeObs({"Ant Cam": dict(GOOD)}); srv.start()
cfg, r = json.loads(json.dumps(L.DEFAULTS)), L.Report()
cfg["obs"]["overlay_url"] = "https://auntcolony.com/overlay"
obs = L.ObsSocket("127.0.0.1", srv.port, PASSWORD)
L.ensure_overlay(obs, cfg, r, False, "Ant Cam")
assert srv.scene == ["Ant Cam", "Antropy Overlay"] and srv.transforms[1]["boundsWidth"] == 1264 and r.changed == 1
n = len([c for c in srv.log if c.startswith(("Set", "Create"))])
L.ensure_overlay(obs, cfg, r, False, "Ant Cam")
assert len([c for c in srv.log if c.startswith(("Set", "Create"))]) == n and r.changed == 1
obs.close()

print("\nwrong password -> refused")
srv = FakeObs({}); srv.start()
try:
    L.ObsSocket("127.0.0.1", srv.port, "nope"); raise SystemExit("should have failed")
except L.WSError as e:
    print("  refused:", e)

print("\nALL MOCK SCENARIOS PASSED")
