"""Stream overlay: the sung line as a transparent web page on this computer only,
for OBS's browser source. Notes: docs/notes/mild-lyrics/online/overlay_page.md."""

from __future__ import annotations

import http.server
import json
import os
import threading
import time

from drawing import gpu_canvas as GC
from popups import desktop_strip as DS

PORTS = range(28974, 28980)     # the first free one: a fixed link survives restarts
TICK_MS = 100                   # how often the window's state is looked at while a page is open
IDLE_MS = 500                   # ...and while none is
JUMP = 0.25                     # seconds off the last state's own clock that count as a seek
KEEP_ALIVE = 5.0                # seconds between states when nothing changed
HOSTS = ("127.0.0.1", "localhost")
CUT = 400
AROUND = 2                      # lines kept before and after the sung one, for the page's column
LOOKS = ["window", "plain"]     # "window": the window's font, colours, alignment, glow and spacing
LINES = ["line", "line + next", "3 lines", "5 lines"]
PLACES = ["bottom", "middle", "top"]
FONT_MOST = 30 * 1024 * 1024    # a font file bigger than this is not served

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Mild Lyrics overlay</title>
<style>
html, body { margin: 0; height: 100%; background: transparent; overflow: hidden; }
body { display: flex; flex-direction: column; justify-content: var(--place, flex-end); font-family: var(--font);
       font-weight: var(--weight, 800); text-align: var(--align); padding: 4vh 4vw; box-sizing: border-box; }
#col { transition: transform .45s cubic-bezier(.2,.8,.2,1); }
#col.jump { transition: none; }
.ln { font-size: var(--size); line-height: calc(1.2 * var(--spacing, 1)); color: var(--dim); white-space: pre-wrap;
      transition: opacity .35s; }
.ln.side { opacity: .55; filter: var(--lift); }
.ln.side.far { opacity: .3; }
#line { color: var(--dim); filter: var(--lift) var(--glow); }
#line.off { opacity: 0; }
#line span { background: linear-gradient(90deg, var(--sung) var(--f, 0%), var(--dim) var(--f, 0%));
             -webkit-background-clip: text; background-clip: text; color: transparent;
             -webkit-text-fill-color: transparent; white-space: pre-wrap; }
#line span.plain { background: none; color: var(--sung); -webkit-text-fill-color: var(--sung); }
#line.duet { --sung: var(--duet); }
#card { position: fixed; left: 4vw; right: 4vw; top: 4vh; text-align: var(--align); font-size: calc(var(--size) * .5);
        color: var(--sung); filter: var(--lift); opacity: 0; transition: opacity .6s; }
#card.on { opacity: 1; }
#card b { display: block; font-size: 1.25em; }
#card i { font-style: normal; opacity: .7; }
</style></head><body>
<div id="card"></div><div id="col"></div>
<script>
const q = new URLSearchParams(location.search), root = document.documentElement.style;
const colour = (v, d) => /^[0-9a-fA-F]{3,8}$/.test(v || "") ? "#" + v : d;
const col = document.getElementById("col"), card = document.getElementById("card");
let st = null, spans = [], key = "", lookKey = "", lineEl = null, lastLead = "", cardSong = "", cardTimer = 0;
function setLook(L) {
  // the window's look, when it sends one; the link's own settings win over it
  const k = JSON.stringify(L || {});
  if (k === lookKey) return; lookKey = k; L = L || {};
  if (L.font_url && !document.getElementById("ff")) {
    const f = document.createElement("style"); f.id = "ff";
    f.textContent = `@font-face { font-family: "MildWindow"; src: url("${L.font_url}"); font-weight: 1 1000; }`;
    document.head.append(f);
  }
  const fam = (q.get("font") || "").replace(/[^\w \-]/g, "")
    || (L.font ? (L.font_url ? '"MildWindow", ' : "") + '"' + L.font.replace(/["\\]/g, "") + '"' : "");
  root.setProperty("--font", (fam ? fam + ", " : "") + "system-ui, sans-serif");
  root.setProperty("--weight", String(Math.max(100, Math.min(1000, parseInt(q.get("weight")) || L.weight || 800))));
  const size = parseFloat(q.get("size"));
  root.setProperty("--size", size ? Math.min(200, Math.max(10, size)) + "px" : (4 * (L.scale || 1)).toFixed(2) + "vw");
  root.setProperty("--sung", colour(q.get("sung"), L.sung || "#ffffff"));
  root.setProperty("--duet", colour(q.get("sung"), L.duet || L.sung || "#ffffff"));
  root.setProperty("--dim", colour(q.get("dim"), `rgba(255,255,255,${L.dim == null ? .45 : L.dim})`));
  const al = q.get("align") || L.align;
  root.setProperty("--align", ["left", "center", "right"].includes(al) ? al : "center");
  root.setProperty("--spacing", String(L.spacing || 1));
  const shadow = (q.get("shadow") || (L.shadow === false ? "0" : "1")) !== "0";
  // the line's letters are see-through (the fill is their background): only a filter shadow works on them
  root.setProperty("--lift", shadow ? "drop-shadow(0 2px 6px rgba(0,0,0,.65))" : "none");
  const g = q.has("glow") ? parseFloat(q.get("glow")) || 0 : (L.glow || 0);
  root.setProperty("--glow", g > 0.01 ? `drop-shadow(0 0 ${(g * 6).toFixed(1)}px ${L.glow_colour || "#ffffff"})` : "");
  const at = q.get("at") || L.at || "bottom";
  root.setProperty("--place", {top: "flex-start", middle: "center"}[at] || "flex-end");
  card.style.top = at === "top" ? "auto" : "4vh"; card.style.bottom = at === "top" ? "4vh" : "auto";
  if (q.get("bg")) document.body.style.background = colour(q.get("bg"), "transparent");    // to look at it outside OBS
  else if (!window.obsstudio) {     // a plain browser tab: white text on its white page shows only shadows
    document.body.style.background = "#16161b";
    if (!document.getElementById("pv")) {
      const pv = document.createElement("div"); pv.id = "pv";
      pv.textContent = "Preview — in OBS this background is see-through";
      pv.style.cssText = "position:fixed;right:1.5vw;bottom:1.5vh;font:600 13px system-ui,sans-serif;color:#fff;opacity:.4";
      document.body.append(pv);
    }
  }
}
function lines() {
  const n = q.get("next") === "0" ? 1 : parseInt(q.get("lines")) || (st && st.look && st.look.lines) || 2;
  return Math.max(1, Math.min(5, n));
}
function row(text, cls) { const el = document.createElement("div"); el.className = "ln " + cls; el.textContent = text; return el; }
function draw() {
  setLook(st && st.look);
  const n = lines(), before = n >= 3 ? (n >= 5 ? 2 : 1) : 0, after = n - 1 - before;
  const k = st ? [st.line, JSON.stringify(st.marks), st.next, (st.before || []).join("\n"), (st.after || []).join("\n"), n, st.duet].join("|") : "";
  if (k !== key) {
    const moved = st && lastLead && st.line && st.line !== lastLead && (st.before || []).slice(-1)[0] === lastLead;
    key = k; col.textContent = ""; spans = [];
    if (st) {
      const prev = (st.before || []).slice(-before);
      prev.forEach((t, i) => col.append(row(t, "side" + (prev.length - i > 1 ? " far" : ""))));
      lineEl = row("", "cur"); lineEl.id = "line"; lineEl.classList.toggle("duet", !!st.duet); col.append(lineEl);
      if (st.line) {
        if (st.marks.length) {
          let at = 0;
          for (const [s, e, a, b] of st.marks) {
            if (a > at) lineEl.append(st.line.slice(at, a));
            const el = document.createElement("span");
            el.textContent = st.line.slice(a, b); lineEl.append(el); spans.push([s, e, el]); at = b;
          }
          if (at < st.line.length) lineEl.append(st.line.slice(at));
          for (const nd of [...lineEl.childNodes]) if (nd.nodeType === 3) {    // the spaces fill with the word before
            const el = document.createElement("span"); el.textContent = nd.textContent; nd.replaceWith(el);
            el.dataset.gap = "1";
          }
        } else {
          const el = document.createElement("span"); el.className = "plain"; el.textContent = st.line; lineEl.append(el);
        }
      } else lineEl.textContent = " ";
      const nexts = [st.next].concat(st.after || []).filter(Boolean).slice(0, after);
      nexts.forEach((t, i) => col.append(row(t, "side next" + (i + 1) + (i ? " far" : ""))));
      if (moved && col.firstChild) {          // the column slides up a line, as the window's does
        const h = col.firstChild.getBoundingClientRect().height;
        col.classList.add("jump"); col.style.transform = `translateY(${h}px)`;
        col.getBoundingClientRect(); col.classList.remove("jump"); col.style.transform = "translateY(0)";
      }
    }
    lastLead = st && st.line || "";
  }
  if (lineEl) lineEl.classList.toggle("off", !(st && st.line && st.playing));
  col.style.opacity = st && st.playing ? 1 : 0;
  const song = st && st.title ? st.title + "\n" + st.artist : "";
  const wantCard = (q.get("card") || (st && st.look && st.look.card === false ? "0" : "1")) !== "0";
  if (song !== cardSong) {
    cardSong = song; clearTimeout(cardTimer); card.classList.remove("on");
    if (song && wantCard) {
      card.innerHTML = ""; const b = document.createElement("b"); b.textContent = st.title;
      const i = document.createElement("i"); i.textContent = st.artist; card.append(b, i);
      card.classList.add("on"); cardTimer = setTimeout(() => card.classList.remove("on"), 6000);
    }
  }
}
function frame() {
  if (st && spans.length && lineEl) {
    const pos = st.pos + (st.playing ? (Date.now() / 1000 - st.at) * st.rate : 0);
    let done = "0%";
    for (const el of lineEl.children) {
      const m = spans.find(x => x[2] === el);
      if (m) {
        const f = m[1] > m[0] ? (pos - m[0]) / (m[1] - m[0]) : (pos >= m[0] ? 1 : 0);
        done = Math.max(0, Math.min(1, f)) * 100 + "%";
        el.style.setProperty("--f", done);
        done = pos >= m[1] ? "100%" : "0%";
      } else el.style.setProperty("--f", done);
    }
  }
  requestAnimationFrame(frame);
}
function listen() {
  const es = new EventSource("/events");
  es.onmessage = ev => { st = JSON.parse(ev.data); draw(); };
  es.onerror = () => { es.close(); st = null; draw(); setTimeout(listen, 2000); };
}
setLook({}); listen(); requestAnimationFrame(frame);
</script></body></html>
"""


def snapshot(st: dict, lines: list, pos: float, rate: float, synced: bool, now: float,
             look: dict | None = None) -> dict:
    """What the page draws from: the lead line at `pos` with its syllable marks and the lines
    around it, on a clock the page can run on (`pos` was read at `at`, wall time)."""
    on = bool(st.get("tid"))
    out = {"line": "", "marks": [], "next": "", "before": [], "after": [], "duet": False,
           "look": look or {}, "pos": round(pos, 3), "at": round(now, 3),
           "rate": float(rate or 1.0), "playing": bool(on and st.get("playing")),
           "title": str(st.get("shown_title") or st.get("title") or "")[:CUT] if on else "",
           "artist": str(st.get("shown_artist") or st.get("artist") or "")[:CUT] if on else ""}
    leads = DS.leads_of(lines)
    got = DS.state(lines, pos, leads) if on and synced else None

    if got is None:
        return out

    ln, nxt = got

    if pos < ln["start"] - 4.0:             # a long intro: nothing sung yet, the first line is what comes
        out["next"] = DS.line_of(ln)[0][:CUT]

        return out

    text, marks = DS.line_of(ln)
    out["line"] = text[:CUT]
    out["marks"] = [[round(s, 3), round(e, 3), a, b] for s, e, a, b in marks if b <= CUT]
    out["next"] = DS.line_of(nxt)[0][:CUT] if nxt is not None else ""
    out["duet"] = bool(ln.get("opposite"))
    k = next((i for i, x in enumerate(leads) if x is ln), -1)

    if k >= 0:
        out["before"] = [DS.line_of(x)[0][:CUT] for x in leads[max(0, k - AROUND):k]]
        out["after"] = [DS.line_of(x)[0][:CUT] for x in leads[k + 2:k + 2 + AROUND - 1]]

    return out


def differs(old: dict | None, new: dict) -> bool:
    """Whether `new` says something a page running on `old` would not already show."""
    if old is None:
        return True

    if any(old.get(k) != new.get(k) for k in ("line", "marks", "next", "before", "after", "duet", "look",
                                              "rate", "playing", "title", "artist")):
        return True

    if new["at"] - old["at"] >= KEEP_ALIVE:
        return True

    ran = (new["at"] - old["at"]) * old["rate"] if old["playing"] else 0.0

    return abs(old["pos"] + ran - new["pos"]) > JUMP


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    hub = None                              # set per server class

    def log_message(self, *_a) -> None:
        pass

    def _local(self) -> bool:
        """This computer asking for this computer: a page elsewhere cannot name us as its own host."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]

        return self.client_address[0] in ("127.0.0.1", "::1") and host in HOSTS

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]

        if not self._local():
            self.send_error(403)
            return

        if path in ("/", "/overlay"):
            body = PAGE.encode("utf-8")

            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        elif path == "/events":
            self._events()
        elif path == "/font" and self.hub.font:
            self._font(self.hub.font)
        else:
            self.send_error(404)

    def _font(self, path: str) -> None:
        """The window's own font file (one the app fetched: OBS cannot see those by name)."""
        try:
            with open(path, "rb") as f:
                body = f.read(FONT_MOST + 1)
        except OSError:
            self.send_error(404)
            return

        if len(body) > FONT_MOST:
            self.send_error(404)
            return

        self.send_response(200)
        self.send_header("Content-Type", "font/otf" if path.lower().endswith(".otf") else "font/ttf")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _events(self) -> None:
        hub = self.hub

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()

        self.close_connection = True

        hub.join(+1)

        seen = -1

        try:
            while not hub.closed:
                with hub.cond:
                    if hub.rev == seen or hub.state is None:
                        hub.cond.wait(KEEP_ALIVE)

                    rev, state = hub.rev, hub.state

                if rev == seen or state is None:
                    self.wfile.write(b": still here\n\n")
                else:
                    seen = rev

                    self.wfile.write(b"data: " + json.dumps(state, ensure_ascii=False).encode("utf-8") + b"\n\n")

                self.wfile.flush()
        except (OSError, ValueError):
            pass
        finally:
            hub.join(-1)


class _Server(http.server.ThreadingHTTPServer):
    """On Windows a reused address is one two programs can hold at once, and a second player's link
    then reached either: taken is taken there."""

    daemon_threads = True
    allow_reuse_address = os.name != "nt"


class Hub:
    """What the server's threads share with the window: the latest state and who is reading."""

    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.state: dict | None = None
        self.rev = 0
        self.readers = 0
        self.closed = False
        self.font = ""                      # the font file /font serves, set by the window's thread

    def join(self, n: int) -> None:
        with self.cond:
            self.readers += n

    def put(self, state: dict) -> None:
        with self.cond:
            self.state = state

            self.rev += 1
            self.cond.notify_all()

    def close(self) -> None:
        with self.cond:
            self.closed = True

            self.cond.notify_all()


class Overlay:
    """`view` is the window. start() serves the page; the window's timer feeds it."""

    def __init__(self, view) -> None:
        from PyQt6.QtCore import QTimer

        self.v = view
        self.hub: Hub | None = None
        self.server = None
        self.port = 0
        self.why = ""
        self.timer = QTimer(view, interval=IDLE_MS, timeout=self.tick)

    def on(self) -> bool:
        return self.server is not None

    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/overlay" if self.on() else ""

    def start(self, ports=PORTS) -> bool:
        if self.on():
            return True

        hub = Hub()
        handler = type("Handler", (_Handler,), {"hub": hub})

        for port in ports:
            try:
                srv = _Server(("127.0.0.1", port), handler)
            except OSError as e:
                self.why = str(e)

                continue

            threading.Thread(target=srv.serve_forever, name="mild-overlay", daemon=True).start()

            self.hub, self.server, self.port, self.why = hub, srv, srv.server_address[1], ""

            self.timer.start()
            return True

        return False

    def stop(self) -> None:
        self.timer.stop()

        srv, hub, self.server, self.hub, self.port = self.server, self.hub, None, None, 0

        if hub is not None:
            hub.close()

        if srv is not None:
            threading.Thread(target=lambda: (srv.shutdown(), srv.server_close()), daemon=True).start()

    def look(self) -> dict:
        """The page's look from the settings: the window's font, colours, alignment, glow and
        spacing (Look: window) or plain white; and the overlay's own lines, place, size, card."""
        v = self.v
        lines = getattr(v, "home_overlay_lines", "line + next")
        out = {"lines": {"line": 1, "3 lines": 3, "5 lines": 5}.get(lines, 2),
               "at": getattr(v, "home_overlay_at", "bottom"), "card": bool(getattr(v, "home_overlay_card", True)),
               "scale": round(float(getattr(v, "home_overlay_size", 1.0) or 1.0), 2)}

        if getattr(v, "home_overlay_look", "window") != "window":
            return out

        hexed = lambda c: c.name() if c is not None else ""     # noqa: E731

        try:
            sung = v.sung_colour()
            duet = v.sung_colour({"opposite": True})
            glow_c = v.glow_colour()
        except Exception:                           # noqa: BLE001  a half-built window
            sung = duet = glow_c = None

        weight = getattr(v, "font_weight", None)
        font_file = ""

        try:
            font_file = v.font_file() if hasattr(v, "font_file") else ""
        except Exception:                           # noqa: BLE001
            font_file = ""

        if self.hub is not None:
            self.hub.font = font_file

        # the page's browser knows an installed font by its own name, not by the one the app gave it
        out.update(font=str(getattr(v, "family", "") or "").replace(GC.ALIAS, ""), font_url="/font" if font_file else "",
                   weight=int(weight) if weight else 900, sung=hexed(sung), duet=hexed(duet),
                   glow_colour=hexed(glow_c),
                   glow=round(float(getattr(v, "glow", 0.0) or 0.0), 2),
                   align={"centre": "center"}.get(getattr(v, "align", "left"), getattr(v, "align", "left")),
                   spacing=round(float(getattr(v, "line_spacing", 1.0) or 1.0), 2),
                   scale=round(out["scale"] * float(getattr(v, "font_scale", 1.0) or 1.0), 2))
        return out

    def now(self) -> dict:
        v = self.v

        return snapshot(v.plugin_state(), v.lines, v.position() - v.track_offset(),
                        float(getattr(v.clock, "rate", 1.0) or 1.0), bool(getattr(v, "synced", False)), time.time(),
                        self.look())

    def tick(self) -> None:
        hub = self.hub

        if hub is None:
            return

        want = TICK_MS if hub.readers else IDLE_MS

        if self.timer.interval() != want:
            self.timer.setInterval(want)

        if not hub.readers:
            return

        try:
            new = self.now()
        except Exception:                           # noqa: BLE001  a half-built window says nothing
            return

        if differs(hub.state, new):
            hub.put(new)
