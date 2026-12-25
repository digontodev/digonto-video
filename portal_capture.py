#!/usr/bin/python3
"""Digonto Video: share ONE window (or a screen) on Wayland, the way Zoom and OBS do it.

Runs with the system's Python (python3-gi + GStreamer), not inside the app: it asks the desktop
(xdg-desktop-portal ScreenCast) which window to share - GNOME / KDE show their own chooser - then reads the
picture from PipeWire and writes it to stdout as frames:  b"DGF1" + width(4) + height(4) + stride(4) + BGRA bytes.
Lines starting with "#" on stderr are messages for the app.

    portal_capture.py [window|screen|both] [max_width]
"""
import os
import struct
import sys

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gio, GLib, Gst  # noqa: E402

KIND = {"screen": 1, "window": 2, "both": 3}.get(sys.argv[1] if len(sys.argv) > 1 else "window", 2)
MAX_W = int(sys.argv[2]) if len(sys.argv) > 2 else 1920
BUS = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
IFACE = "org.freedesktop.portal.ScreenCast"


def say(msg):
    sys.stderr.write("#" + msg + "\n")
    sys.stderr.flush()


class Portal:
    def __init__(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.sender = self.bus.get_unique_name()[1:].replace(".", "_")
        self.n = 0
        self.loop = GLib.MainLoop()

    def _request(self, method, args, options):
        """call a portal method that answers later with a Response signal on its request object"""
        self.n += 1
        token = f"digonto{os.getpid()}_{self.n}"
        options["handle_token"] = GLib.Variant("s", token)
        req = f"/org/freedesktop/portal/desktop/request/{self.sender}/{token}"
        result = {}

        def on_response(_c, _s, _p, _i, _sig, params):
            code, res = params.unpack()
            result["code"], result["res"] = code, res
            self.loop.quit()
        sub = self.bus.signal_subscribe(BUS, "org.freedesktop.portal.Request", "Response", req, None,
                                        Gio.DBusSignalFlags.NO_MATCH_RULE, on_response)
        v = GLib.Variant("(" + "".join(a.get_type_string() for a in args) + "a{sv})", tuple(args) + (options,))
        self.bus.call_sync(BUS, PATH, IFACE, method, v, None, Gio.DBusCallFlags.NONE, -1, None)
        self.loop.run()
        self.bus.signal_unsubscribe(sub)
        if result.get("code") != 0:
            raise SystemExit(10 if result.get("code") == 1 else 11)      # 1 = the user pressed Cancel
        return result["res"]

    def start(self):
        res = self._request("CreateSession", [], {"session_handle_token": GLib.Variant("s", f"digonto{os.getpid()}")})
        session = res["session_handle"]
        self._request("SelectSources", [GLib.Variant("o", session)], {
            "types": GLib.Variant("u", KIND), "multiple": GLib.Variant("b", False),
            "cursor_mode": GLib.Variant("u", 2)})                        # 2 = the mouse pointer is in the picture
        res = self._request("Start", [GLib.Variant("o", session), GLib.Variant("s", "")], {})
        streams = res.get("streams") or []
        if not streams:
            raise SystemExit(12)
        node = streams[0][0]
        ret, fds = self.bus.call_with_unix_fd_list_sync(
            BUS, PATH, IFACE, "OpenPipeWireRemote", GLib.Variant("(oa{sv})", (session, {})),
            GLib.VariantType("(h)"), Gio.DBusCallFlags.NONE, -1, None, None)
        fd = fds.get(ret.unpack()[0])
        return fd, node


def main():
    Gst.init(None)
    fd, node = Portal().start()
    say(f"node {node}")
    pipe = Gst.parse_launch(
        f"pipewiresrc fd={fd} path={node} do-timestamp=true keepalive-time=1000 always-copy=true ! "
        "videoconvert ! videoscale ! videorate ! "
        f"video/x-raw,format=BGRA,framerate=30/1 ! appsink name=out emit-signals=false max-buffers=2 drop=true sync=false")
    sink = pipe.get_by_name("out")
    pipe.set_state(Gst.State.PLAYING)
    out = sys.stdout.buffer
    while True:
        sample = sink.emit("try-pull-sample", 5 * Gst.SECOND)
        if sample is None:
            if sink.get_property("eos"):
                break
            continue
        s = sample.get_caps().get_structure(0)
        w, h = s.get_value("width"), s.get_value("height")
        buf = sample.get_buffer()
        ok, info = buf.map(Gst.MapFlags.READ)
        if not ok:
            continue
        try:
            stride = len(info.data) // h if h else w * 4
            out.write(b"DGF1" + struct.pack("<III", w, h, stride))
            out.write(info.data)
            out.flush()
        except BrokenPipeError:
            break
        finally:
            buf.unmap(info)
    pipe.set_state(Gst.State.NULL)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        say(f"error {e}")
        raise SystemExit(13)
