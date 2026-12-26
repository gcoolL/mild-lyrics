// Mild Lyrics' Worker: animated covers for Discord, the TTML Editor's
// multiplayer relay, the player's listen along, the plugin marketplace and
// the shared splitting dictionary.
// One free Cloudflare account.
//
// ---------------------------------------------------------------- covers
// Discord shows a cover by fetching a public URL from its own servers, so a
// GIF made on somebody's machine has to live somewhere it can be fetched.
// This is that somewhere, in one KV namespace bound as ART. The app makes the
// GIF (a Worker has 10ms of CPU, far too little for ffmpeg) and puts it here
// once; everyone after that is handed the same one.
//
//   GET/HEAD /a/<key>.gif   the GIF, or 404
//   PUT      /a/<key>.gif   store it, once. Headers:
//                             X-Source: the Apple stream it was made from
//                           body: the GIF
//
// The upload address ships inside the app, so anyone can find it. What is
// stored is therefore held to what it claims to be:
//   - <key> is the first 32 hex of sha256(X-Source), so a key belongs to one
//     stream and cannot be picked freely;
//   - X-Source must be an Apple animated-cover stream, and Apple must answer
//     for it -- an album with no animation has no key at all;
//   - written once: a key that has a GIF keeps it;
//   - a real GIF, at most MAX_BYTES.
// What none of that can prove is that the GIF is a picture OF that stream.
//
// ----------------------------------------------------------------- rooms
// A multiplayer session's relay, so that nobody in it learns anybody else's
// IP address: every editor talks to the room (a Durable Object, bound as
// ROOMS), and the room passes datagrams between the host and each joiner.
//
//   GET /room/<32 hex>?as=host&k=<32 hex>   the host's WebSocket
//   GET /room/<32 hex>?as=join              a joiner's
//
// What goes through is the editors' QUIC: encrypted end to end, under a
// certificate the invite pins, so the room relays bytes it cannot read. A
// joiner's binary message goes to the host with the joiner's member number
// in front (4 bytes, big-endian); the host's carries the number of the joiner
// it is for, and goes to that joiner without it. Joiners never reach each
// other. On connecting, each side is told its number: {"t":"you","m":n}.
//
// The room id is in the invite, so anyone holding an invite can knock; what
// lets them in is the editors' own token and certificate, not this. The host
// key `k` is the host's alone: the first host to arrive keeps the room under
// it, so a joiner cannot take the host's place. Nothing is recorded about
// anyone, addresses included, and a room forgets everything when it empties.
// Sockets use the hibernation API, so an idle room costs nothing.
//
// ---------------------------------------------------------------- listen
// The player's listen along: one person shares what they play, anyone with
// the invite follows it in their own Spotify. A Durable Object (LISTENS)
// per session, which only passes the sharer's messages on:
//
//   GET /listen/<32 hex>?as=host&k=<32 hex>   the sharer's WebSocket
//   GET /listen/<32 hex>?as=hear              a listener's
//
// Built to cost as little as possible: the sharer sends one message when the
// song, the pause or the place in it changes, and nothing in between;
// listeners send nothing at all (one that does is closed), and what goes out
// to them is free. Each message is the sharer's state, encrypted under a key
// only the invite carries, so the room holds bytes it cannot read. The last
// one is kept in the sharer's socket attachment, for whoever joins next.
// On connecting each side is told {"t":"you","now":<ms>,"n":<listeners>};
// the sharer hears {"t":"n","n":k} as listeners come and go, listeners hear
// {"t":"gone"} when the sharer's socket closes.
//
//   GET /r#<code>      the phone remote's page: it joins /listen/<room>?as=ctl,
//                      shows the sharer's sealed state, lyrics and queue, and sends
//                      sealed commands. A sharer's message over STATE_MAX (up to
//                      EXTRA_MAX) is passed on but not kept.
//   GET /f?family=&w=  that page's lyric font from Google Fonts, its files at
//                      /f/<path>: fetched here, so Google never sees the phone.
//   GET /privacy       PRIVACY.md, on GitHub
//   GET /l#<invite>    what the Discord card's "Listen along" button opens:
//                      a page that hands the invite to the app through a
//                      mild-lyrics:// link. The invite is after '#', which a
//                      browser never sends, so this Worker does not see it.
//
// --------------------------------------------------------------- plugins
//   GET/HEAD /plugins/index.json          what the app's Browse lists
//   GET/HEAD /plugins/<id>/<version>.zip  one release, never replaced
//   POST     /plugins/submit               a zip for review (X-Plugin: id version)
//
// tools/publish_plugin.py beside this file writes the listing; a submission waits under
// submissions/, unlisted and unreadable here, until it is reviewed there.
// Downloads are counted in one Durable Object (COUNTS): an address once a
// day per plugin, known by a keyed hash deleted at 00:00 UTC, key and all. The listing is
// served with each plugin's count added as "downloads".
// ---------------------------------------------------------------- splits
// The TTML Editor's shared splitting dictionary: how words are cut into
// syllables, one list per language, that anyone can add to. One Durable
// Object (SPLITS) per language.
//
//   GET  /splits/<lang>        {"v": n, "words": {word: {"ways": [[...]],
//                              "locked": bool}}}; ETag "v<n>", so asking
//                              again with If-None-Match is a 304
//   POST /splits/<lang>        {"word", "ways": [["pro", "cess"], ...]}: the
//                              last entry for a word wins; [] removes it.
//                              423 if the word is locked. Or many at once:
//                              {"entries": [{"word", "ways"}, ...]}, answered
//                              {"done": [...], "same": [...], "refused": {w: why}}
//   POST /splits/<lang>/lock   {"word" or "words": [...], "lock": bool}, X-Owner-Hash: the
//                              sha256 hex of the SPLITS_OWNER secret's
//                              UTF-8 (`wrangler secret put`). A hash, so a
//                              secret with accents survives being a header.
//
// What is stored is only the word and its pieces, and every way must spell
// the word. Writes are counted per address (a keyed hash, deleted at 00:00 UTC) so one
// address cannot fill the day's allowance; a write that changes nothing is
// not a write, and neither counts nor moves the version.
const SPLITS = /^\/splits\/([a-z]{2,3})(\/lock)?$/;
const SPLIT_WORD = /^[\p{Ll}\p{Lo}\p{M}\p{Nd}'’-]{1,48}$/u;
const SPLIT_WAYS = 4;              // ways kept for one word
const SPLIT_PIECES = 24;           // pieces in one way
const SPLIT_PER_DAY = 300;         // writes from one address
const SPLIT_BATCH = 500;           // words in one request
const SPLIT_BODY = 256 * 1024;     // bytes in one request

const MAX_BYTES = 2 * 1024 * 1024;
const SOURCE = /^https:\/\/mvod\.itunes\.apple\.com\/itunes-assets\/[A-Za-z0-9._\/-]+\.m3u8$/;
const PATH = /^\/a\/([0-9a-f]{32})\.gif$/;
const ROOM = /^\/room\/([0-9a-f]{32})$/;
const SUBMIT_MAX = 5 * 1024 * 1024;
const SUBMIT_QUEUE = 50;           // waiting at once
const SUBMIT_PER_HOUR = 3;         // from one address
const SUBMIT_DAYS = 30;            // an unreviewed one is forgotten after
const SUBMIT_WHAT = /^([a-z0-9][a-z0-9_-]{0,47}) ([0-9A-Za-z.+-]{1,32})$/;
const PLUGIN = /^\/plugins\/(index\.json|[a-z0-9][a-z0-9_-]{0,47}\/[0-9A-Za-z.+-]{1,32}\.zip)$/;
const ROOM_MAX = 12;            // sockets in one room: a host and its joiners
const DATAGRAMS_MAX = 65536;    // bytes in one message, a batch of datagrams
// Every message into a room is counted against the day's allowance, so a
// socket sending far more than any session needs -- an editor stuck in a
// loop, say -- is closed. Per minute, a joiner's; a host speaks to each of
// its joiners, so it gets that many times over. A busy session (four people
// each acting four times a second, nonstop) is about 500 a joiner.
const FLOOD_WINDOW = 60_000;
const FLOOD_MAX = 1200;
const FLOOD_CODE = 4029;        // the editor does not come back after this one
const LISTEN = /^\/listen\/([0-9a-f]{32})$/;
const REPO = "https://github.com/gcoolL/mild-lyrics";
const LISTEN_MAX = 64;          // sockets in one: the sharer and its listeners
const STATE_MAX = 1024;         // bytes in one state: it is kept in an attachment
const EXTRA_MAX = 49152;        // bytes in one larger message (a remote's lyrics or queue): passed on, not kept
const ASK_MAX = 400;            // bytes in one suggestion from a listener, sealed
const ASK_GAP = 5000;           // ms between two from one listener; sooner is a flood
const ASK_ROOM = 12;            // a minute from all of a room's listeners; more are dropped
const CTL_FLOOD = 90;           // a remote's commands a minute; more is a flood
const LISTEN_FLOOD = 60;        // the sharer's messages a minute; a song is one or two
const CONNECT = /^\/connect\/([0-9a-f]{32})$/;
const DEVICE = /^[0-9a-f]{16}$/;
const CONNECT_MAX = 8;          // devices in one: someone's phones and computers
const CONNECT_FLOOD = 60;       // one device's messages a minute

async function keyOf(source) {
  const digest = await crypto.subtle.digest(
    "SHA-256", new TextEncoder().encode(source));
  return [...new Uint8Array(digest)]
    .map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 32);
}

function say(status, text) {
  return new Response(text + "\n", {
    status, headers: { "content-type": "text/plain; charset=utf-8" } });
}

// ----------------------------------------------------------------- fonts
const FONT_FILES = "https://fonts.gstatic.com/s/";
const FONT_FILE = /^\/f\/([A-Za-z0-9_-]+(?:\/[A-Za-z0-9_-]+)*\.woff2)$/;
const FONT_NAME = /^[A-Za-z0-9 ]{1,60}$/;
// A fixed browser, so the answer is woff2; nothing of the phone's is passed on.
const FONT_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36";

async function font(req, url) {
  if (req.method !== "GET") return say(405, "GET");
  const file = url.pathname.match(FONT_FILE);
  if (file) {
    const got = await fetch(FONT_FILES + file[1]);
    if (!got.ok) return say(404, "no such font");
    return new Response(got.body, { headers: {
      "content-type": "font/woff2", "cache-control": "public, max-age=31536000, immutable" } });
  }
  const family = url.searchParams.get("family") || "";
  if (url.pathname !== "/f" || !FONT_NAME.test(family)) return say(404, "no such font");
  const w = Math.max(100, Math.min(900, Math.round(Number(url.searchParams.get("w"))) || 900));
  const some = [...new Set([400, 600, 700, w])].sort((a, b) => a - b).join(";");
  for (const axis of [":wght@100..900", ":wght@" + some, ""]) {
    const got = await fetch("https://fonts.googleapis.com/css2?family="
      + family.replace(/ /g, "+") + axis + "&display=swap", { headers: { "user-agent": FONT_UA } });
    if (!got.ok) continue;
    return new Response((await got.text()).replaceAll(FONT_FILES, "/f/"), { headers: {
      "content-type": "text/css; charset=utf-8", "cache-control": "public, max-age=604800" } });
  }
  return say(404, "no such font");
}

// ------------------------------------------------------------- addresses
// An address is counted by a hash under a random key of its object's own, made
// each day and deleted with the day's hashes at 00:00 UTC. Says who `ip` is today.
function dayTables(sql) {
  sql.exec("CREATE TABLE IF NOT EXISTS daykey (day INTEGER PRIMARY KEY, k TEXT NOT NULL)");
  // No key: any rows here were hashed without one, before 2026-12-24.
  if (!sql.exec("SELECT 1 FROM daykey").toArray().length) sql.exec("DELETE FROM seen");
}

function dayForget(sql) {
  sql.exec("DELETE FROM seen");
  sql.exec("DELETE FROM daykey");
}

async function dayWho(ctx, ip) {
  const sql = ctx.storage.sql;
  const day = Math.floor(Date.now() / 86400000);
  let row = sql.exec("SELECT k FROM daykey WHERE day = ?", day).toArray()[0];
  if (!row) {
    dayForget(sql);
    row = { k: crypto.randomUUID() + crypto.randomUUID() };
    sql.exec("INSERT INTO daykey (day, k) VALUES (?, ?)", day, row.k);
    await ctx.storage.setAlarm((day + 1) * 86400000);
  }
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey(
    "raw", enc.encode(row.k), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", key, enc.encode(ip || "")));
  return [...mac.slice(0, 16)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

// How many uploads `ip` sent this hour; `add` counts one more.
async function uploads(env, ip, add) {
  const obj = env.COUNTS.get(env.COUNTS.idFromName("submissions"));
  const r = await obj.fetch("https://counts/uploads", {
    method: "POST", body: JSON.stringify({ ip, add }) });
  return (await r.json()).n;
}

async function submit(req, env) {
  const size = Number(req.headers.get("content-length") || 0);
  if (!size) return say(411, "send a Content-Length");
  if (size > SUBMIT_MAX) return say(413, "too big: 5 MB at most");
  const what = (req.headers.get("x-plugin") || "").match(SUBMIT_WHAT);
  if (!what) return say(400, "send X-Plugin: <id> <version>");
  const ip = req.headers.get("cf-connecting-ip") || "";
  if (await uploads(env, ip, false) >= SUBMIT_PER_HOUR) return say(429, "three an hour at most; try again later");
  const queue = await env.ART.list({ prefix: "submissions/", limit: SUBMIT_QUEUE });
  if (queue.keys.length >= SUBMIT_QUEUE) return say(503, "the review queue is full; try again in a few days");
  const body = await req.arrayBuffer();
  if (body.byteLength > SUBMIT_MAX) return say(413, "too big: 5 MB at most");
  const head = new Uint8Array(body, 0, Math.min(4, body.byteLength));
  if (head.length < 4 || head[0] !== 0x50 || head[1] !== 0x4b || head[2] !== 3 || head[3] !== 4) {
    return say(415, "not a zip");
  }
  const id = Date.now().toString(36) + "-" + crypto.randomUUID().slice(0, 8);
  await env.ART.put("submissions/" + id + ".zip", body, {
    expirationTtl: SUBMIT_DAYS * 86400,
    metadata: { id: what[1], version: what[2], size: body.byteLength,
                at: new Date().toISOString() },
  });
  await uploads(env, ip, true);
  return say(202, `received as ${id}; it is listed once it has been reviewed`);
}

function counts(env) {
  return env.COUNTS.get(env.COUNTS.idFromName("plugins"));
}

// The listing with the counts in; as stored, if the counts cannot be had.
async function counted(env, body) {
  try {
    const n = await (await counts(env).fetch("https://counts/")).json();
    const index = JSON.parse(new TextDecoder().decode(body));
    for (const e of index.plugins || []) e.downloads = n[e.id] || 0;
    return new TextEncoder().encode(JSON.stringify(index));
  } catch (e) {
    return body;
  }
}

async function plugin(req, env, ctx, name) {
  if (req.method !== "GET" && req.method !== "HEAD") return say(405, "GET or HEAD");
  let body = await env.ART.get("plugins/" + name, "arrayBuffer");
  if (!body) {
    const r = say(404, "no such plugin");
    r.headers.set("cache-control", "no-store");
    return r;
  }
  const index = name === "index.json";
  if (index) {
    body = await counted(env, body);
  } else if (req.method === "GET") {
    const ip = req.headers.get("cf-connecting-ip") || "";
    ctx.waitUntil(counts(env).fetch("https://counts/", {
      method: "POST", body: JSON.stringify({ id: name.split("/")[0], ip }),
    }).catch(() => {}));
  }
  return new Response(req.method === "HEAD" ? null : body, {
    headers: {
      "content-type": index ? "application/json; charset=utf-8" : "application/zip",
      "content-length": String(body.byteLength),
      "cache-control": index ? "public, max-age=300"
                             : "public, max-age=31536000, immutable",
    },
  });
}

export default {
  async fetch(req, env, ctx) {
    const url = new URL(req.url);
    const r = url.pathname.match(ROOM);
    if (r) {
      if (req.headers.get("upgrade") !== "websocket") return say(426, "WebSocket only");
      return env.ROOMS.get(env.ROOMS.idFromName(r[1])).fetch(req);
    }
    if (url.pathname === "/f" || url.pathname.startsWith("/f/")) return font(req, url);
    if (url.pathname === "/privacy") return Response.redirect(REPO + "/blob/main/PRIVACY.md", 302);
    if (url.pathname === "/l") {
      return new Response(LISTEN_PAGE, { headers: {
        "content-type": "text/html; charset=utf-8",
        "cache-control": "public, max-age=86400",
        "referrer-policy": "no-referrer",
      } });
    }
    if (url.pathname === "/c") {
      return new Response(CONNECT_PAGE, { headers: {
        "content-type": "text/html; charset=utf-8",
        "cache-control": "public, max-age=300",
        "referrer-policy": "no-referrer",
      } });
    }
    if (url.pathname === "/r") {
      return new Response(REMOTE_PAGE, { headers: {
        "content-type": "text/html; charset=utf-8",
        "cache-control": "public, max-age=300",
        "referrer-policy": "no-referrer",
      } });
    }
    const cn = url.pathname.match(CONNECT);
    if (cn) {
      if (req.headers.get("upgrade") !== "websocket") return say(426, "WebSocket only");
      return env.CONNECTS.get(env.CONNECTS.idFromName(cn[1])).fetch(req);
    }
    const l = url.pathname.match(LISTEN);
    if (l) {
      if (req.headers.get("upgrade") !== "websocket") return say(426, "WebSocket only");
      return env.LISTENS.get(env.LISTENS.idFromName(l[1])).fetch(req);
    }
    if (url.pathname === "/plugins/submit") {
      return req.method === "POST" ? submit(req, env) : say(405, "POST");
    }
    const pl = url.pathname.match(PLUGIN);
    if (pl) return plugin(req, env, ctx, pl[1]);
    const sp = url.pathname.match(SPLITS);
    if (sp) return splits(req, env, sp[1], Boolean(sp[2]));
    const m = url.pathname.match(PATH);
    if (!m) return say(404, "not here");
    const key = m[1];

    if (req.method === "GET" || req.method === "HEAD") {
      const gif = await env.ART.get(key, "arrayBuffer");
      if (!gif) {
        // Not kept: a cover can be stored a moment after this is asked --
        // and KV reaches other locations up to a minute later -- so nothing
        // on the way, Discord's image proxy included, should hold on to
        // the miss.
        const r = say(404, "no cover");
        r.headers.set("cache-control", "no-store");
        return r;
      }
      return new Response(req.method === "HEAD" ? null : gif, {
        headers: {
          "content-type": "image/gif",
          "content-length": String(gif.byteLength),
          // A key is one stream, written once: it never changes.
          "cache-control": "public, max-age=31536000, immutable",
        },
      });
    }

    if (req.method !== "PUT") return say(405, "GET, HEAD or PUT");

    const source = req.headers.get("x-source") || "";
    if (!SOURCE.test(source)) return say(400, "not an Apple cover stream");
    if ((await keyOf(source)) !== key) return say(400, "key is not the stream's");
    if (await env.ART.get(key, "arrayBuffer")) return say(409, "already have it");

    const size = Number(req.headers.get("content-length") || 0);
    if (size > MAX_BYTES) return say(413, "too big");
    const body = await req.arrayBuffer();
    if (body.byteLength > MAX_BYTES) return say(413, "too big");
    const head = new TextDecoder().decode(new Uint8Array(body, 0, 6));
    if (head !== "GIF89a" && head !== "GIF87a") return say(415, "not a GIF");

    const apple = await fetch(source, { headers: { "user-agent": "Mozilla/5.0" } });
    if (!apple.ok || !(await apple.text()).startsWith("#EXTM3U")) {
      return say(400, "Apple does not know that stream");
    }

    await env.ART.put(key, body);
    return say(201, "stored");
  },
};

// ------------------------------------------------------------------ rooms
const KEY = /^[0-9a-f]{32}$/;

export class Room {
  constructor(ctx, env) {
    this.ctx = ctx;
    // In memory only: storage writes are counted too. Hibernating forgets
    // it -- and a room quiet enough to hibernate is not flooding.
    this.rate = new Map();
  }

  async fetch(req) {
    const url = new URL(req.url);
    const as = url.searchParams.get("as");
    if (as !== "host" && as !== "join") return say(400, "as=host or as=join");
    const live = this.ctx.getWebSockets();
    if (live.length >= ROOM_MAX) return say(429, "this session is full");

    let mid = 0;
    if (as === "host") {
      const k = url.searchParams.get("k") || "";
      if (!KEY.test(k)) return say(400, "no host key");
      const hash = await keyOf(k);
      const kept = await this.ctx.storage.get("host");
      if (kept && kept !== hash) return say(403, "this room has another host");
      if (!kept) await this.ctx.storage.put("host", hash);
      // A host coming back takes over from its own dropped socket.
      for (const old of this.ctx.getWebSockets("host")) {
        try { old.close(4000, "the host connected again"); } catch (e) {}
      }
    } else {
      mid = ((await this.ctx.storage.get("next")) || 0) + 1;
      await this.ctx.storage.put("next", mid);
    }

    const [client, server] = Object.values(new WebSocketPair());
    this.ctx.acceptWebSocket(server, [as === "host" ? "host" : "m" + mid]);
    server.serializeAttachment({ as, mid });
    server.send(JSON.stringify({ t: "you", m: mid }));
    return new Response(null, { status: 101, webSocket: client });
  }

  async webSocketMessage(ws, msg) {
    if (typeof msg === "string") return;        // nothing to say in text
    if (msg.byteLength > DATAGRAMS_MAX + 4) return;
    const me = ws.deserializeAttachment() || {};
    if (this._flooding(ws, me)) return;
    if (me.as === "join") {
      const host = this.ctx.getWebSockets("host")[0];
      if (!host) return;
      const out = new Uint8Array(4 + msg.byteLength);
      new DataView(out.buffer).setUint32(0, me.mid);
      out.set(new Uint8Array(msg), 4);
      try { host.send(out); } catch (e) {}
    } else if (me.as === "host" && msg.byteLength > 4) {
      const to = new DataView(msg).getUint32(0);
      const peer = this.ctx.getWebSockets("m" + to)[0];
      if (peer) {
        try { peer.send(msg.slice(4)); } catch (e) {}
      }
    }
  }

  _flooding(ws, me) {
    const now = Date.now();
    let r = this.rate.get(ws);
    if (!r || now - r.t > FLOOD_WINDOW) this.rate.set(ws, (r = { t: now, n: 0 }));
    const cap = FLOOD_MAX * (me.as === "host"
      ? Math.max(1, this.ctx.getWebSockets().length - 1) : 1);
    if (++r.n <= cap) return false;
    this.rate.delete(ws);
    try { ws.close(FLOOD_CODE, "far more traffic than a session needs"); } catch (e) {}
    return true;
  }

  async webSocketClose(ws, code, reason) {
    this.rate.delete(ws);
    try { ws.close(1000, "bye"); } catch (e) {}
    this._gone(ws);
    await this._empty(ws);
  }

  async webSocketError(ws) {
    this._gone(ws);
    await this._empty(ws);
  }

  // Somebody's connection closed: the other side is told, so the editors
  // need no keepalives of their own to find out (and messages out of a room
  // are free; the keepalives coming in were not). A joiner gone is said to
  // the host; the host gone, to every joiner -- unless it has already come
  // back on a new socket, which is what closed this one.
  _gone(ws) {
    const me = ws.deserializeAttachment() || {};
    const say = (to, m) => {
      try { to.send(JSON.stringify({ t: "gone", m })); } catch (e) {}
    };
    if (me.as === "join") {
      for (const h of this.ctx.getWebSockets("host")) say(h, me.mid);
    } else if (me.as === "host") {
      if (this.ctx.getWebSockets("host").some((h) => h !== ws)) return;
      for (const w of this.ctx.getWebSockets()) {
        if (w !== ws && (w.deserializeAttachment() || {}).as === "join") say(w, 0);
      }
    }
  }

  async _empty(gone) {
    // Everyone gone: the room keeps nothing, not even who hosted it.
    if (this.ctx.getWebSockets().every((w) => w === gone)) {
      await this.ctx.storage.deleteAll();
    }
  }
}

// ----------------------------------------------------------------- listen
const REMOTE_PAGE = `<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#1c1c1e">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<title>Remote · Mild Lyrics</title>
<style>
:root{color-scheme:dark;--ink:#fff;--dim:rgba(255,255,255,.6);--faint:rgba(255,255,255,.3);--track:rgba(255,255,255,.2);
--ease:cubic-bezier(.22,.9,.24,1);--ls:clamp(27px,7.6vw,36px)}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:#1c1c1e;color:var(--ink);overflow:hidden;overscroll-behavior:none;-webkit-tap-highlight-color:transparent}
body{font:16px/1.3 var(--lf,x),-apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",Roboto,system-ui,sans-serif;-webkit-font-smoothing:antialiased;
-webkit-user-select:none;user-select:none;-webkit-touch-callout:none}
button{font:inherit;color:inherit;background:none;border:0;padding:0;cursor:pointer;-webkit-tap-highlight-color:transparent}
svg{display:block;fill:currentColor}
/* the cover, drawn tiny and blown up: a soft wash of its colours, slowly turning */
#bg{position:fixed;inset:0;overflow:hidden;background:#3a3a40}
#bg canvas{position:absolute;left:50%;top:50%;width:170vmax;height:170vmax;margin:-85vmax 0 0 -85vmax;
opacity:0;transition:opacity 1.2s ease;animation:spin 70s linear infinite;will-change:transform}
#bg canvas.b{width:120vmax;height:120vmax;margin:-60vmax 0 0 -10vmax;animation-duration:52s;animation-direction:reverse}
#bg canvas.on{opacity:1}#bg canvas.b.on{opacity:.75}
#bg::after{content:"";position:absolute;inset:0;background:linear-gradient(rgba(0,0,0,.18),rgba(0,0,0,.34))}
@keyframes spin{to{transform:rotate(1turn)}}
.paused #bg canvas{animation-play-state:paused}
@media (prefers-reduced-motion:reduce){#bg canvas{animation:none}}
#app{position:relative;height:100%;height:100dvh;max-width:520px;margin:0 auto;display:flex;flex-direction:column;
padding:max(env(safe-area-inset-top),8px) 26px max(env(safe-area-inset-bottom),14px)}
#grab{width:38px;height:5px;border-radius:3px;background:var(--faint);margin:4px auto 10px;flex:none}
/* the small head that stands in for the cover in the lyrics and queue views */
#mini{display:flex;align-items:center;gap:14px;flex:none;height:0;opacity:0;overflow:hidden;transition:height .45s var(--ease),opacity .3s,margin .45s var(--ease);cursor:pointer}
.m-lyr #mini,.m-que #mini{height:64px;opacity:1;margin:0 0 6px}
.cov{width:64px;height:64px;border-radius:7px;overflow:hidden;flex:none;background:rgba(255,255,255,.12);box-shadow:0 6px 18px rgba(0,0,0,.3)}
.cov img{width:100%;height:100%;object-fit:cover;display:block}.cov img:not([src]){display:none}
.tt{min-width:0;flex:1}
/* this phone's lead on the lyrics: shown with the lyrics only */
#lead{display:none;align-items:center;gap:2px;flex:none;color:var(--dim);font-size:13px;font-weight:650;font-variant-numeric:tabular-nums;cursor:default}
.m-lyr #lead{display:flex}
#lead button{width:34px;height:34px;border-radius:50%;display:grid;place-items:center;font-size:20px;font-weight:600;color:#fff;background:rgba(255,255,255,.1)}
#lead button.pr{background:rgba(255,255,255,.24)}
#lv{min-width:52px;text-align:center;line-height:1.1}#lv small{display:block;font-size:10px;font-weight:600;opacity:.8}
.t1,.t2{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.t1{font-weight:650;font-size:17px}.t2{color:var(--dim);font-size:16px}
#stage{position:relative;flex:1;min-height:0}
.view{position:absolute;inset:0;opacity:0;pointer-events:none;transition:opacity .35s ease,transform .45s var(--ease);transform:translateY(14px)}
.m-now #nowv,.m-lyr #lyrv,.m-que #quev{opacity:1;pointer-events:auto;transform:none}
#nowv{display:flex;align-items:center;justify-content:center}
#bigwrap{width:min(100%,46dvh);aspect-ratio:1;border-radius:10px;overflow:hidden;background:rgba(255,255,255,.1);
box-shadow:0 22px 60px rgba(0,0,0,.45);transition:transform .7s cubic-bezier(.3,1.45,.45,1),box-shadow .7s;display:grid;place-items:center}
.paused #bigwrap{transform:scale(.78);box-shadow:0 10px 30px rgba(0,0,0,.3)}
#big{width:100%;height:100%;object-fit:cover;display:block}
#note{width:34%;color:var(--faint)}
#meta{flex:none;display:flex;align-items:center;margin:22px 0 14px;transition:opacity .3s}
.m-lyr #meta,.m-que #meta{display:none}
#title{font-weight:700;font-size:21px}#artist{font-size:20px}
/* lyrics */
/* the view clips: it reaches the screen's edges so a glyph or glow past the column's start is not cut,
   the words kept in the column by as much padding */
#lyrv{left:-26px;right:-26px;padding:0 26px;overflow:hidden;-webkit-mask-image:linear-gradient(transparent,#000 9%,#000 82%,transparent);mask-image:linear-gradient(transparent,#000 9%,#000 82%,transparent);touch-action:none}
#lyr{position:relative;padding-bottom:60vh;will-change:transform}
.ln{font-size:var(--ls);font-weight:var(--lw,800);line-height:1.16;padding:13px 0;color:var(--faint);
scale:.965;transform-origin:left center;transition:transform .8s var(--ease),scale .8s var(--ease),filter .6s ease,color .5s ease;cursor:pointer;overflow-wrap:anywhere;
text-wrap:balance}
.ln.on,.ln.bg{scale:1}
/* the lines near the sung one move in the wave and are blurred: each its own layer, so the move and the
   blur are the compositor's; far lines hold none (a layer for each of 99 lines cost frames) */
.ln.nr{will-change:transform,filter}
/* not the sung line: a filter layer cuts its words' glow off at the line's box, a hard line under them */
.ln.nr.on{will-change:transform}
.ln.opp{text-align:right;transform-origin:right center;padding-left:12%}
.ln:not(.opp){padding-right:8%}
.ln.bg{font-size:calc(var(--ls)*.62);padding-top:0;margin-top:-6px}
.ln.done{color:var(--faint)}
.wd{display:inline-block;white-space:nowrap;transition:transform .6s var(--ease)}
/* Firefox puts text under a flat translation on whole pixels: a 2px lift moved in two hops. A 3D
   transform keeps it in between (and the held letters inside), and is as sharp at rest; it costs
   Firefox about a tenth more work on every word, so only a word while it moves (.mv) has it. */
.ln.on .wd{transform:translateY(var(--y,0px));will-change:transform}
.ln.on .wd.mv{transform:perspective(1000px) translate3d(0,var(--y,0px),.01px)}
.ch,.ci,.wf{display:inline-block}
.ch{position:relative;z-index:0;transition:transform .4s var(--ease)}
.ln.on .ch{transition:none;will-change:transform}
/* the glow copy lies behind its letter (absolute, it had painted over it and blurred the letter itself) */
.cg{position:absolute;left:0;top:0;z-index:-1;color:#fff;opacity:0;filter:blur(calc(var(--r,4px) * 1.5));pointer-events:none}
.ln:not(.on) .cg{display:none}
.ln.on .wf,.ln.on .ci{color:transparent;-webkit-background-clip:text;background-clip:text;
background-image:linear-gradient(90deg,#fff var(--a,-20px),rgba(255,255,255,.32) var(--b,0px))}
/* The fill is a background cut to the letters, painted only inside its box: the box gets room round the
   glyphs so tall letters, descenders and overhangs at the sides keep their colour. Above and below it is
   given back by margins. At the sides negative margins cost half the frame rate at 6x CPU, so the width
   is given back elsewhere: a word's by narrower spaces and the row pulled back by as much. A held
   letter has room both sides given back by margins (tighter spacing instead left its right side out of
   the box, cut off once it grew); there are few of them, all on the sung line. */
.wf{padding:.2em .12em;margin:-.2em 0}
.wd.hw{padding:0 .12em}
/* no space between two words (unspaced CJK) gives no room back, so they have none on that side */
.wd.zl .wf,.wd.zl.hw{padding-left:0}.wd.zr .wf,.wd.zr.hw{padding-right:0}
#lyr .ln{word-spacing:-.24em;margin-left:-.12em}
#lyr .ln.opp{margin-left:0;margin-right:-.12em}
#lyr .dots{margin-left:.12em}
.ci{padding:.2em .12em;margin:-.2em -.12em}
.ln.plain.on{color:#fff}
.dots{display:flex;gap:9px;padding:16px 0 12px;opacity:.35;transition:opacity .5s,transform .8s var(--ease)}
.dots i{width:12px;height:12px;border-radius:50%;background:#fff;opacity:var(--o,.3);transform:scale(var(--k,.85));transition:opacity .2s}
.ln.on .dots{opacity:1}
.cred{padding:30px 8% 0 0;color:var(--dim);font-size:14px;font-weight:600;line-height:1.4;transition:transform .8s var(--ease)}
.cred div+div{margin-top:6px}
.cred a{color:inherit;text-decoration:underline;text-decoration-color:rgba(255,255,255,.35);text-underline-offset:3px}
.msg{position:absolute;inset:0;pointer-events:none;display:grid;place-items:center;text-align:center;color:var(--dim);font-size:18px;font-weight:600;padding:20px}
#flat{position:absolute;inset:0;overflow-y:auto;touch-action:pan-y;padding:20px 26px 40vh;-webkit-mask-image:none}
#flat .ln{color:rgba(255,255,255,.85);cursor:default;font-size:calc(var(--ls)*.82);padding:8px 0}
#back{position:absolute;right:26px;bottom:18%;padding:9px 15px;border-radius:20px;background:rgba(255,255,255,.18);
-webkit-backdrop-filter:blur(20px);backdrop-filter:blur(20px);font-size:14px;font-weight:600;opacity:0;pointer-events:none;transition:opacity .3s}
#back.on{opacity:1;pointer-events:auto}
/* queue */
#quev{overflow-y:auto;touch-action:pan-y;-webkit-mask-image:linear-gradient(transparent,#000 4%,#000 92%,transparent);mask-image:linear-gradient(transparent,#000 4%,#000 92%,transparent);padding:10px 0 30px}
.qh{font-size:20px;font-weight:700;margin:8px 0 2px}.qs{color:var(--dim);font-size:14px;margin:0 0 10px}
#priv{display:block;margin:18px 0 8px;color:var(--dim);font-size:12px;text-align:center;text-decoration:none}
.qr{display:flex;align-items:center;gap:13px;padding:7px 8px;margin:0 -8px;border-radius:10px;transition:background .2s,opacity .2s;cursor:pointer}
.qr:active{background:rgba(255,255,255,.12)}
.qr.x{opacity:.55;cursor:default}.qr.x:active{background:none}
.qr.go{opacity:.4}
.qr .cov{width:48px;height:48px;border-radius:6px;box-shadow:none}
.qr .t1{font-size:16px;font-weight:550}.qr .t2{font-size:14px}
.qr .d{color:var(--dim);font-size:14px;font-variant-numeric:tabular-nums}
.qe{color:var(--dim);padding:30px 0;text-align:center}
/* controls */
#ctl{flex:none}
.bar{position:relative;height:28px;display:flex;align-items:center;cursor:pointer;touch-action:none}
.bar .tr{flex:1;height:7px;border-radius:4px;background:var(--track);overflow:hidden;transition:height .25s var(--ease)}
.bar .fi{height:100%;width:0;background:rgba(255,255,255,.62);border-radius:inherit;transition:background .2s}
.bar.held .tr{height:13px;border-radius:7px}.bar.held .fi{background:#fff}
#scrub{margin:2px 0 0}
.times{display:flex;justify-content:space-between;color:var(--dim);font-size:12px;font-weight:600;font-variant-numeric:tabular-nums;margin:2px 0 0;transition:color .2s}
.held+.times{color:#fff}
#keys{display:flex;align-items:center;justify-content:space-evenly;margin:12px 0 14px}
.k{position:relative;display:grid;place-items:center;width:76px;height:76px;border-radius:50%;transition:transform .25s var(--ease)}
.k::before{content:"";position:absolute;inset:0;border-radius:50%;background:rgba(255,255,255,.16);transform:scale(.6);opacity:0;transition:transform .3s var(--ease),opacity .3s}
.k{touch-action:manipulation}.k.pr{transform:scale(.86)}.k.pr::before{transform:scale(1);opacity:1}
.k svg{position:relative;width:42px;height:42px}#play svg{width:52px;height:52px}
.m-lyr #keys,.m-que #keys{margin:6px 0 8px}
.m-lyr .k,.m-que .k{width:64px;height:64px}
#volrow{display:flex;align-items:center;gap:12px;color:var(--dim)}
#volrow svg{width:16px;height:16px;flex:none}#volrow svg.hi{width:20px;height:20px}
#vol{flex:1}#vol .tr{height:7px}
#tabs{display:flex;justify-content:space-around;align-items:center;margin:16px 0 0;color:var(--dim)}
.tb{width:44px;height:44px;border-radius:12px;display:grid;place-items:center;transition:background .25s,color .25s}
.tb svg{width:22px;height:22px}
.tb.on{background:rgba(255,255,255,.22);color:#fff}
#say{position:fixed;inset:0;display:grid;place-items:center;text-align:center;padding:30px;font-size:17px;font-weight:600;color:var(--dim);pointer-events:none;transition:opacity .4s}
#say:empty{opacity:0}
#say b{display:block;color:#fff;font-size:22px;margin:0 0 8px}
#app.wait{opacity:.0;pointer-events:none}
#app{transition:opacity .5s}
@media (min-height:820px){#keys{margin:22px 0 22px}}
@media (max-height:640px){#tabs{margin-top:8px}#meta{margin:14px 0 8px}.k{width:62px;height:62px}}
</style></head><body class="m-now paused">
<div id="bg"><canvas class="a" width="48" height="48"></canvas><canvas class="b" width="48" height="48"></canvas></div>
<div id="app" class="wait">
 <div id="grab"></div>
 <div id="mini"><div class="cov"><img id="mcov" alt="" referrerpolicy="no-referrer"></div><div class="tt"><div class="t1" id="mtitle"></div><div class="t2" id="martist"></div></div>
  <div id="lead"><button id="ldn" type="button" aria-label="Lyrics later">&minus;</button><div id="lv"></div><button id="lup" type="button" aria-label="Lyrics earlier">+</button></div></div>
 <div id="stage">
  <div class="view" id="nowv"><div id="bigwrap"><img id="big" alt="" referrerpolicy="no-referrer" hidden>
   <svg id="note" viewBox="0 0 24 24"><path d="M9 17.5a3 3 0 1 1-2-2.83V5.6c0-.47.33-.88.79-.98l10-2.2A1 1 0 0 1 19 3.4v11.1a3 3 0 1 1-2-2.83V7.24l-8 1.76z"/></svg></div></div>
  <div class="view" id="lyrv"><div id="lyr"></div><div class="msg" id="lmsg"></div><button id="back" type="button">Back to the line</button></div>
  <div class="view" id="quev"><div class="qh">Playing Next</div><div class="qs" id="qsrc"></div><div id="qlist"></div><a id="priv" href="/privacy" target="_blank" rel="noopener">Privacy</a></div>
 </div>
 <div id="meta"><div class="tt"><div class="t1" id="title"></div><div class="t2" id="artist"></div></div></div>
 <div id="ctl">
  <div class="bar" id="scrub"><div class="tr"><div class="fi"></div></div></div>
  <div class="times"><span id="pos">0:00</span><span id="rem"></span></div>
  <div id="keys">
   <button class="k" id="prev" type="button" aria-label="Previous"><svg viewBox="0 0 24 24" style="transform:scaleX(-1)"><path d="M2.5 6.6v10.8c0 1 1.1 1.6 1.9 1L11 13.6v3.8c0 1 1.1 1.6 1.9 1l7.9-5.4c.7-.5.7-1.5 0-2L12.9 5.6c-.8-.6-1.9 0-1.9 1v3.8L4.4 5.6c-.8-.6-1.9 0-1.9 1z"/></svg></button>
   <button class="k" id="play" type="button" aria-label="Play"><svg viewBox="0 0 24 24"><path id="pp" d="M7 5.2v13.6c0 .8.9 1.3 1.6.85l10.5-6.8a1 1 0 0 0 0-1.7L8.6 4.35C7.9 3.9 7 4.4 7 5.2z"/></svg></button>
   <button class="k" id="next" type="button" aria-label="Next"><svg viewBox="0 0 24 24"><path d="M2.5 6.6v10.8c0 1 1.1 1.6 1.9 1L11 13.6v3.8c0 1 1.1 1.6 1.9 1l7.9-5.4c.7-.5.7-1.5 0-2L12.9 5.6c-.8-.6-1.9 0-1.9 1v3.8L4.4 5.6c-.8-.6-1.9 0-1.9 1z"/></svg></button>
  </div>
  <div id="volrow"><svg viewBox="0 0 24 24"><path d="M4 9h3.2L12 4.8c.6-.5 1.5-.1 1.5.7v13c0 .8-.9 1.2-1.5.7L7.2 15H4a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1z"/></svg>
   <div class="bar" id="vol"><div class="tr"><div class="fi"></div></div></div>
   <svg class="hi" viewBox="0 0 24 24"><path d="M3 9h3.2L11 4.8c.6-.5 1.5-.1 1.5.7v13c0 .8-.9 1.2-1.5.7L6.2 15H3a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1zm12.2-.9a.9.9 0 0 1 1.27.1 6 6 0 0 1 0 7.6.9.9 0 1 1-1.37-1.17 4.2 4.2 0 0 0 0-5.26.9.9 0 0 1 .1-1.27zm3.1-2.6a.9.9 0 0 1 1.27.08 10 10 0 0 1 0 12.84.9.9 0 1 1-1.35-1.19 8.2 8.2 0 0 0 0-10.46.9.9 0 0 1 .08-1.27z"/></svg></div>
  <div id="tabs">
   <button class="tb" id="tlyr" type="button" aria-label="Lyrics"><svg viewBox="0 0 24 24"><path d="M5 3h14a3 3 0 0 1 3 3v9a3 3 0 0 1-3 3h-6.6l-4.7 3.6c-.66.5-1.6.03-1.6-.8V18H5a3 3 0 0 1-3-3V6a3 3 0 0 1 3-3zm3.7 4.2c-1.2 0-2 .9-2 2s.8 1.9 1.8 1.9c-.1.8-.6 1.4-1.4 1.7l.4.9c1.8-.5 3-1.9 3-3.8 0-1.6-.8-2.7-1.8-2.7zm6 0c-1.2 0-2 .9-2 2s.8 1.9 1.8 1.9c-.1.8-.6 1.4-1.4 1.7l.4.9c1.8-.5 3-1.9 3-3.8 0-1.6-.8-2.7-1.8-2.7z"/></svg></button>
   <button class="tb" id="teq" type="button" aria-label="Stereo Enhancer" hidden><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/></svg></button>
   <button class="tb" id="tque" type="button" aria-label="Playing next"><svg viewBox="0 0 24 24"><path d="M3.5 5h1a1.2 1.2 0 0 1 0 2.4h-1a1.2 1.2 0 0 1 0-2.4zm5 0h12a1.2 1.2 0 0 1 0 2.4h-12a1.2 1.2 0 0 1 0-2.4zm-5 5.8h1a1.2 1.2 0 0 1 0 2.4h-1a1.2 1.2 0 0 1 0-2.4zm5 0h12a1.2 1.2 0 0 1 0 2.4h-12a1.2 1.2 0 0 1 0-2.4zm-5 5.8h1a1.2 1.2 0 0 1 0 2.4h-1a1.2 1.2 0 0 1 0-2.4zm5 0h12a1.2 1.2 0 0 1 0 2.4h-12a1.2 1.2 0 0 1 0-2.4z"/></svg></button>
  </div>
 </div>
</div>
<div id="say"></div>
<script>
// BLAKE2b (keyed, with personalisation) and the room's sealing, as listen_along.py has them.
var M64 = (1n << 64n) - 1n;
var IV = [0x6a09e667f3bcc908n, 0xbb67ae8584caa73bn, 0x3c6ef372fe94f82bn, 0xa54ff53a5f1d36f1n,
          0x510e527fade682d1n, 0x9b05688c2b3e6c1fn, 0x1f83d9abfb41bd6bn, 0x5be0cd19137e2179n];
var SIGMA = [[0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15],[14,10,4,8,9,15,13,6,1,12,0,2,11,7,5,3],
  [11,8,12,0,5,2,15,13,10,14,3,6,7,1,9,4],[7,9,3,1,13,12,11,14,2,6,5,10,4,0,15,8],
  [9,0,5,7,2,4,10,15,14,1,11,12,6,8,3,13],[2,12,6,10,0,11,8,3,4,13,7,5,15,14,1,9],
  [12,5,1,15,14,13,4,10,0,7,6,3,9,2,8,11],[13,11,7,14,12,1,3,9,5,0,15,4,8,6,2,10],
  [6,15,14,9,11,3,0,8,12,2,13,7,1,4,10,5],[10,2,8,4,7,6,1,5,15,11,9,14,3,12,13,0]];
function rotr(x, n) { return ((x >> n) | (x << (64n - n))) & M64; }
function word(b, i) { var x = 0n; for (var j = 7; j >= 0; j--) x = (x << 8n) | BigInt(b[i + j]); return x; }
function blake2b(data, key, size, person) {
  var p = new Uint8Array(64);
  p[0] = size; p[1] = key ? key.length : 0; p[2] = 1; p[3] = 1;
  if (person) p.set(person, 48);
  var h = IV.map(function (v, i) { return v ^ word(p, i * 8); });
  var buf = data;
  if (key && key.length) {
    buf = new Uint8Array(128 + data.length);
    buf.set(key, 0); buf.set(data, 128);
  }
  var n = buf.length, blocks = Math.max(1, Math.ceil(n / 128));
  for (var bi = 0; bi < blocks; bi++) {
    var block = new Uint8Array(128), last = bi === blocks - 1;
    block.set(buf.subarray(bi * 128, Math.min(n, bi * 128 + 128)));
    var m = []; for (var i = 0; i < 16; i++) m.push(word(block, i * 8));
    var v = h.concat(IV);
    v[12] ^= BigInt(last ? n : (bi + 1) * 128);
    if (last) v[14] ^= M64;
    var G = function (a, b, c, d, x, y) {
      v[a] = (v[a] + v[b] + x) & M64; v[d] = rotr(v[d] ^ v[a], 32n);
      v[c] = (v[c] + v[d]) & M64;     v[b] = rotr(v[b] ^ v[c], 24n);
      v[a] = (v[a] + v[b] + y) & M64; v[d] = rotr(v[d] ^ v[a], 16n);
      v[c] = (v[c] + v[d]) & M64;     v[b] = rotr(v[b] ^ v[c], 63n);
    };
    for (var r = 0; r < 12; r++) {
      var s = SIGMA[r % 10];
      G(0, 4, 8, 12, m[s[0]], m[s[1]]);   G(1, 5, 9, 13, m[s[2]], m[s[3]]);
      G(2, 6, 10, 14, m[s[4]], m[s[5]]);  G(3, 7, 11, 15, m[s[6]], m[s[7]]);
      G(0, 5, 10, 15, m[s[8]], m[s[9]]);  G(1, 6, 11, 12, m[s[10]], m[s[11]]);
      G(2, 7, 8, 13, m[s[12]], m[s[13]]); G(3, 4, 9, 14, m[s[14]], m[s[15]]);
    }
    for (var k = 0; k < 8; k++) h[k] ^= v[k] ^ v[k + 8];
  }
  var out = new Uint8Array(size);
  for (var o = 0; o < size; o++) out[o] = Number((h[o >> 3] >> BigInt(8 * (o & 7))) & 0xffn);
  return out;
}
function ascii(s) { var b = new Uint8Array(s.length); for (var i = 0; i < s.length; i++) b[i] = s.charCodeAt(i); return b; }
function cat(a, b) { var o = new Uint8Array(a.length + b.length); o.set(a, 0); o.set(b, a.length); return o; }
function derive(secret, what, n) { return blake2b(new Uint8Array(0), secret, n, ascii("ml-listen-" + what)); }
function hex(b) { var s = ""; for (var i = 0; i < b.length; i++) s += (b[i] < 16 ? "0" : "") + b[i].toString(16); return s; }
function stream(secret, nonce, n) {
  var key = derive(secret, "enc", 32), out = new Uint8Array(n);
  for (var i = 0; i * 64 < n; i++) {
    var ctr = new Uint8Array(8); ctr[7] = i & 255; ctr[6] = (i >> 8) & 255;
    var blk = blake2b(cat(nonce, ctr), key, 64, null);
    out.set(blk.subarray(0, Math.min(64, n - i * 64)), i * 64);
  }
  return out;
}
function seal(secret, data, nonce) {
  var ks = stream(secret, nonce, data.length), body = new Uint8Array(data.length);
  for (var i = 0; i < data.length; i++) body[i] = data[i] ^ ks[i];
  var tag = blake2b(cat(nonce, body), derive(secret, "mac", 32), 16, null);
  return cat(cat(nonce, body), tag);
}
function unseal(secret, blob) {
  if (blob.length < 32) return null;
  var nonce = blob.subarray(0, 16), body = blob.subarray(16, blob.length - 16), tag = blob.subarray(blob.length - 16);
  var want = blake2b(cat(nonce, body), derive(secret, "mac", 32), 16, null), bad = 0;
  for (var i = 0; i < 16; i++) bad |= tag[i] ^ want[i];
  if (bad) return null;
  var ks = stream(secret, nonce, body.length), out = new Uint8Array(body.length);
  for (var j = 0; j < body.length; j++) out[j] = body[j] ^ ks[j];
  return out;
}
var $ = function (id) { return document.getElementById(id); };
var code = location.hash.slice(1), secret = null, ws = null, off = 0, st = null, tries = 0, sent = 0;
var lyr = null, que = null, rows = [], tops = [], anchor = -1, follow = true, userOff = 0, idle = 0, lastHi = 0, mode = "now";
var PLAY = "M7 5.2v13.6c0 .8.9 1.3 1.6.85l10.5-6.8a1 1 0 0 0 0-1.7L8.6 4.35C7.9 3.9 7 4.4 7 5.2z";
var PAUSE = "M6.5 4h3a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-3a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1zm8 0h3a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-3a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1z";
function say(s, head) {
  var el = $("say"); el.textContent = "";
  if (!s) return;
  if (head) { var b = document.createElement("b"); b.textContent = head; el.appendChild(b); }
  el.appendChild(document.createTextNode(s));
}
function shown(on) { $("app").classList.toggle("wait", !on); }
function b64(s) {
  s = s.replace(/-/g, "+").replace(/_/g, "/"); while (s.length % 4) s += "=";
  var raw = atob(s), b = new Uint8Array(raw.length);
  for (var i = 0; i < raw.length; i++) b[i] = raw.charCodeAt(i);
  return b;
}
function clock(s) { s = Math.max(0, Math.floor(s)); return Math.floor(s / 60) + ":" + ("0" + s % 60).slice(-2); }
// Inside a frame the time is the frame's own (rAF's vsync stamp on the wall clock), not when the
// callback happened to run: a late callback had moved a slow lift or fill unevenly.
var frameAt = null, perfBase = null;
function wall() { return frameAt != null ? frameAt : Date.now(); }
function now() { return wall() / 1000 + off; }
function rawWhere() { return !st ? 0 : Math.min(st.len || 1e9, st.pos + (st.on ? Math.max(0, now() - st.at) * (st.rate || 1) : 0)); }
// A small correction (a new state, a better clock) is eased in over 0.4 s rather than jumped to.
var slew = 0, slewAt = 0;
function where() {
  var w = rawWhere();
  if (!slew || !st || !st.on) return w;
  var k = 1 - (wall() - slewAt) / 400;
  if (k <= 0) { slew = 0; return w; }
  return Math.max(0, w + slew * k);
}
function eased(was) {
  var d = was == null ? 1e9 : was - rawWhere();
  if (Math.abs(d) < .6) { slew = d; slewAt = wall(); } else slew = 0;
}
function buzz() { try { if (navigator.vibrate) navigator.vibrate(8); } catch (e) {} }
function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text) e.textContent = text; return e; }

// ---------------------------------------------------------------- the cover and its wash
var artNow = "";
function setArt(url) {
  if (url === artNow) return;
  artNow = url;
  var imgs = [$("big"), $("mcov")];
  var cvs = document.querySelectorAll("#bg canvas");
  if (!url) {
    imgs.forEach(function (i) { i.removeAttribute("src"); });
    $("big").hidden = true; $("note").style.display = "";
    cvs.forEach(function (c) { c.classList.remove("on"); });
    return;
  }
  $("big").src = url; $("mcov").src = url;
  $("big").onload = function () { $("big").hidden = false; $("note").style.display = "none"; };
  var im = new Image(); im.referrerPolicy = "no-referrer";
  im.onload = function () {
    if (artNow !== url) return;
    // Blurred once, here, into a 48px canvas: shown huge, its own smooth scaling is the rest of the
    // blur. A CSS blur on the big layer is redone every frame and halved the frame rate on a phone.
    var small = document.createElement("canvas"); small.width = small.height = 12;
    var sg = small.getContext("2d");
    cvs.forEach(function (c, n) {
      sg.clearRect(0, 0, 12, 12);
      // the second wash is a corner of the cover, so the two drift apart in colour
      if (n) sg.drawImage(im, im.width * .35, im.height * .35, im.width * .65, im.height * .65, 0, 0, 12, 12);
      else sg.drawImage(im, 0, 0, 12, 12);
      var g = c.getContext("2d");
      g.clearRect(0, 0, 48, 48);
      g.imageSmoothingQuality = "high";
      if ("filter" in g) g.filter = "blur(5px) saturate(1.7)";
      g.drawImage(small, -8, -8, 64, 64);
      if (n) {                               // the drifting one is a soft round blob: no edge ever shows
        g.filter = "none";
        g.globalCompositeOperation = "destination-in";
        var r = g.createRadialGradient(24, 24, 0, 24, 24, 24);
        r.addColorStop(0, "rgba(0,0,0,1)"); r.addColorStop(.55, "rgba(0,0,0,.8)"); r.addColorStop(1, "rgba(0,0,0,0)");
        g.fillStyle = r; g.fillRect(0, 0, 48, 48);
        g.globalCompositeOperation = "source-over";
      }
      c.classList.add("on");
    });
  };
  im.src = url;
}

// ---------------------------------------------------------------- now playing
function draw() {
  if (!st) return;
  var t = st.title || "Nothing playing", a = st.artist || "";
  $("title").textContent = t; $("artist").textContent = a;
  $("mtitle").textContent = t; $("martist").textContent = a;
  document.title = st.title ? st.title + " · Mild Lyrics" : "Remote · Mild Lyrics";
  $("pp").setAttribute("d", st.on ? PAUSE : PLAY);
  $("play").setAttribute("aria-label", st.on ? "Pause" : "Play");
  document.body.classList.toggle("paused", !st.on);
  setArt(st.art && st.art.indexOf("https://") === 0 ? st.art : "");
  if (!vol.held && typeof st.vol === "number") vol.set(st.vol);
  $("volrow").style.visibility = typeof st.vol === "number" ? "" : "hidden";
  var eq = st.eq && typeof st.eq === "object" ? st.eq : null;   // the Stereo Enhancer (older apps: none)
  $("teq").hidden = !eq;
  $("teq").classList.toggle("on", !!(eq && eq.on));
  $("teq").setAttribute("aria-label", eq ? "Stereo Enhancer: " + (eq.on ? "on, " + (eq.p || "") : "off") : "Stereo Enhancer");
  lyricsMsg();                               // also clears "Finding the lyrics…" once the state names the lyrics held
  wake();
}

// A bar that is dragged, not tapped: the scrubber and the volume.
function Bar(id, moved, done) {
  var b = $(id), fi = b.querySelector(".fi"), self = { held: false, v: 0 };
  self.set = function (v) { self.v = Math.max(0, Math.min(1, v)); fi.style.width = (self.v * 100) + "%"; };
  function at(e) { var r = b.querySelector(".tr").getBoundingClientRect(); return (e.clientX - r.left) / r.width; }
  b.addEventListener("pointerdown", function (e) {
    self.held = true; b.classList.add("held"); b.setPointerCapture(e.pointerId); self.set(at(e)); if (moved) moved(self.v);
  });
  b.addEventListener("pointermove", function (e) { if (self.held) { self.set(at(e)); if (moved) moved(self.v); } });
  function up() { if (!self.held) return; self.held = false; b.classList.remove("held"); done(self.v); }
  b.addEventListener("pointerup", up); b.addEventListener("pointercancel", up);
  return self;
}
var scrub = Bar("scrub", function (v) { times(v * (st && st.len || 0)); }, function (v) {
  if (!st || !st.len) return;
  var x = Math.round(st.len * v * 10) / 10;
  cmd("seek", x); st.pos = x; st.at = now(); buzz();
});
var volAt = 0;
var vol = Bar("vol", function (v) {
  if (Date.now() - volAt > 250) { volAt = Date.now(); cmd("vol", Math.round(v * 100) / 100); }
}, function (v) { cmd("vol", Math.round(v * 100) / 100); if (st) st.vol = v; });
function times(p) {
  $("pos").textContent = clock(p);
  $("rem").textContent = st && st.len ? "−" + clock(st.len - p) : "";
}

// ---------------------------------------------------------------- lyrics
function lyricsMsg() {
  var m = "", s = lyr && lyr.k === (st && st.lk) ? lyr.s : (st && st.lk ? "loading" : "");
  if (!st || !st.title) m = "";
  else if (!window.DecompressionStream) m = "This browser is too old to show the lyrics here.";
  else if (s === "loading" || s === "pending") m = "Finding the lyrics…";
  else if (s === "none" || (s === "ready" && !rows.length && !lyr.flat)) m = "No lyrics for this song.";
  $("lmsg").textContent = m;
}
function words(text, s, e) {
  // line-timed text: a word each, timed by its letters, as Mild Lyrics fills it
  var ws = text.split(" ").filter(Boolean), total = 0, out = [], t = s;
  ws.forEach(function (w) { total += w.length; });
  ws.forEach(function (w, i) {
    var end = i === ws.length - 1 || e == null ? e : t + (e - s) * w.length / (total || 1);
    if (!CJK.test(w)) { out.push([t, end, w, 0]); t = end; return; }
    // unspaced CJK: a word a character, with no space between, so the line can wrap
    var cs = Array.from(w), t0 = t;
    cs.forEach(function (c, k) {
      var ce = k === cs.length - 1 || end == null ? end : t0 + (end - t0) * (k + 1) / cs.length;
      out.push([t, ce, c, k === cs.length - 1 ? 0 : 2]); t = ce;
    });
  });
  return out;
}
// amll's knobs as the window has them (state.fx): pop, rise, Pop linger, Pop only past, glow, Glow long words
var fx = [1, 1, 0, 0, 1, 0], probe = null;
function clamp(x) { return x < 0 ? 0 : x > 1 ? 1 : x; }
function bez(x1, y1, x2, y2) {
  return function (x) {
    if (x <= 0) return 0;
    if (x >= 1) return 1;
    var lo = 0, hi = 1, u = x;
    for (var i = 0; i < 22; i++) {
      u = (lo + hi) / 2;
      var cx = 3 * x1 * u * (1 - u) * (1 - u) + 3 * x2 * u * u * (1 - u) + u * u * u;
      if (cx < x) lo = u; else hi = u;
    }
    return 3 * y1 * u * (1 - u) * (1 - u) + 3 * y2 * u * u * (1 - u) + u * u * u;
  };
}
var BIN = bez(.2, .4, .58, 1), BOUT = bez(.3, 0, .58, 1), EOUT = bez(0, 0, .58, 1), LEAD = .06;
function empEase(x) { return x <= 0 || x >= 1 ? 0 : x < .5 ? BIN(x / .5) : 1 - BOUT((x - .5) / .5); }
var BS = String.fromCharCode(92), LETTER = new RegExp("[" + BS + "p{L}" + BS + "p{N}]", "u"),   // no backslash may stand in this page
    RTL = /[֐-ࣿיִ-﷿ﹰ-﻿]/;
var ZWSP = String.fromCharCode(0x200b);    // a place to wrap between words written without a space
var CJK = /[぀-ヿ⺀-⿟㐀-䶿一-鿿]/, KANA = /[぀-ヿ]/, SMALL_KANA = "ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶー";
function lettersOf(core) {
  // as the column reads them (renderers._letters_of): a kana two (a small one or ー one), a kanji three
  var cs = Array.from(core);
  if (!cs.some(function (c) { return CJK.test(c); })) return cs.filter(function (c) { return LETTER.test(c); }).length;
  return cs.reduce(function (n, c) {
    return n + (KANA.test(c) ? (SMALL_KANA.indexOf(c) >= 0 ? 1 : 2) : CJK.test(c) ? 3 : LETTER.test(c) ? 1 : 0);
  }, 0);
}
// Unspaced CJK cut into words as the column cuts them (Amll.cjk_words), for a window that has not (no cj):
// Japanese where a word starts (the browser's segmenter standing in for pykakasi), other CJK a
// syllable at a time; punctuation stays with the one before. A cut is joined = 2.
var jaSeg = null;
try { if (window.Intl && Intl.Segmenter) jaSeg = new Intl.Segmenter("ja", { granularity: "word" }); } catch (e) {}
function jaStarts(text) {
  if (!jaSeg || !KANA.test(text)) return null;
  var out = {};
  try { Array.from(jaSeg.segment(text)).forEach(function (g) { out[g.index] = 1; }); } catch (e) { return null; }
  return out;
}
function cjkCut(syl) {
  syl = syl.map(function (y) { return y.slice(); });
  for (var i = 0; i < syl.length;) {
    var j = i;
    while (j < syl.length - 1 && syl[j][3] === 1) j++;
    var run = syl.slice(i, j + 1), text = run.map(function (y) { return String(y[2]); }).join("");
    if (j > i && CJK.test(text)) {
      var starts = jaStarts(text), at = 0;
      run.forEach(function (y, k) {
        var core = String(y[2]), ink = at;
        at += core.length;               // offsets in UTF-16 units, as the segmenter gives them
        if (!k || !LETTER.test(core)) return;
        var prev = String(run[k - 1][2]), a = CJK.test(prev.slice(-1)), b = CJK.test(core.charAt(0));
        if ((a || b) && (!starts || !(a && b) || starts[ink])) run[k - 1][3] = 2;
      });
    }
    i = j + 1;
  }
  return syl;
}
function held(core, dur) {
  // amll's gate: held rather than merely long, by a bar per letter (Amll.emphasised)
  if (RTL.test(core)) return false;
  var n = lettersOf(core), bar = fx[3] > 0 ? fx[3] : 1;
  return n > 1 && dur >= bar * Math.max(.8, Math.pow(n / 4.5, .6));
}
function buildLyrics() {
  var box = $("lyr"); box.textContent = ""; rows = []; anchor = -1; userOff = 0; follow = true; lastY = null; near = [];
  var old = $("flat"); if (old) old.remove();
  $("back").classList.remove("on");
  if (!lyr || lyr.s !== "ready") { lyricsMsg(); return; }
  var lines = lyr.lines || [];
  if (!lines.some(function (r) { return Array.isArray(r); })) {
    var flat = el("div"); flat.id = "flat";
    lines.forEach(function (r) { flat.appendChild(el("div", "ln", Array.isArray(r) ? "" : r)); });
    credits(flat);
    $("lyrv").insertBefore(flat, $("lmsg")); lyr.flat = true; lyricsMsg(); return;
  }
  var lvl = -1;
  lines.forEach(function (r) {
    if (!Array.isArray(r)) return;
    var s = r[0], e = r[1] == null ? r[0] + 4 : r[1], f = r[2], d = el("div", "ln");
    if (!(f & 2)) lvl++;
    // an ad-lib is blurred as the line it belongs to, not as a line of its own
    var row = { s: s, e: e, f: f, el: d, sy: [], words: [], lvl: Math.max(0, lvl) };
    if (f & 1) d.classList.add("opp");
    if (f & 2) d.classList.add("bg");
    if (f & 4) {
      var dots = el("div", "dots"); for (var i = 0; i < 3; i++) dots.appendChild(el("i"));
      d.appendChild(dots); row.dots = dots.children;
    } else {
      // joined: 1 the word goes on, 2 a new word with no space before it (unspaced CJK, cut as the column cuts it)
      var syl = Array.isArray(r[3]) ? (lyr.cj ? r[3] : cjkCut(r[3])) : words(r[3], s, e), group = [], tight = false;
      syl.forEach(function (y, i) {
        group.push({ s: y[0] == null ? s : y[0], e: y[1] == null ? (y[0] == null ? s : y[0]) + .3 : y[1], text: y[2] });
        if (y[3] === 1 && i < syl.length - 1) return;
        var wd = el("span", "wd"), word = { el: wd, sy: group, s: group[0].s, e: group[group.length - 1].e, ch: null };
        var host_ = wd;
        word.core = group.map(function (g) { return g.text; }).join("");
        if (held(word.core, word.e - word.s)) { word.ch = []; wd.classList.add("hw"); }
        else { word.fill = host_ = el("span", "wf"); wd.appendChild(host_); }
        group.forEach(function (g) {
          g.el = el("span", "sy"); host_.appendChild(g.el); g.word = word;
          if (!word.ch) { g.el.textContent = g.text; return; }
          g.ch = []; g.el.classList.add("lt");
          Array.from(g.text).forEach(function (c) {
            // the letter moves as a wrapper; its glow is a blurred copy behind it whose opacity alone
            // changes, so no filter sits on the text cut to its letters (Chrome can drop such text)
            var it = { el: el("span", "ch"), glow: el("span", "cg", c), ink: el("span", "ci", c), syl: g };
            it.glow.setAttribute("aria-hidden", "true");
            it.el.appendChild(it.glow); it.el.appendChild(it.ink);
            g.el.appendChild(it.el); g.ch.push(it); word.ch.push(it);
          });
        });
        if (row.words.length) d.appendChild(document.createTextNode(tight ? ZWSP : " "));
        if (tight) { wd.classList.add("zl"); row.words[row.words.length - 1].el.classList.add("zr"); }
        tight = y[3] === 2;
        d.appendChild(wd); row.words.push(word); row.sy = row.sy.concat(group); group = [];
      });
    }
    d.onclick = function () { if (moved < 8 && st) { cmd("seek", Math.max(0, Math.round((row.s + (st.off || 0)) * 100) / 100)); st.pos = row.s + (st.off || 0); st.at = now(); buzz(); follow = true; userOff = 0; $("back").classList.remove("on"); place(true); } };
    box.appendChild(d); rows.push(row);
  });
  credits(box);
  lyricsMsg();
  measure();
}
// The window's credit block, under the last line: who wrote it, where the lyrics are from, who timed them.
function credits(box) {
  var cr = Array.isArray(lyr.cr) ? lyr.cr : [], hot = Array.isArray(lyr.crl) ? lyr.crl : [];
  if (!cr.length) return;
  var c = el("div", "cred");
  cr.forEach(function (t, i) {
    // a row's links, as the window has them (a source's terms may ask for them): its words that name them
    var row = el("div"), rest = String(t), links = Array.isArray(hot[i]) ? hot[i] : [];
    links.forEach(function (l) {
      var name = String(l[0] || ""), url = String(l[1] || ""), at = name ? rest.indexOf(name) : -1;
      if (at < 0 || url.indexOf("https://") !== 0) return;
      if (at) row.appendChild(document.createTextNode(rest.slice(0, at)));
      var a = el("a", "", name); a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer";
      a.onclick = function (e) { if (moved >= 8) e.preventDefault(); };   // the end of a drag is no tap
      row.appendChild(a); rest = rest.slice(at + name.length);
    });
    if (rest) row.appendChild(document.createTextNode(rest));
    c.appendChild(row);
  });
  box.appendChild(c);
}
// Where an element sits in the column, before any transform: offsets summed up to #lyr, since which
// ancestor the browser measures from differs between a letter (positioned) and its syllable.
function xIn(e) { var x = 0, box = $("lyr"); while (e && e !== box) { x += e.offsetLeft; e = e.offsetParent; } return x; }
function yIn(e) { var y = 0, box = $("lyr"); while (e && e !== box) { y += e.offsetTop; e = e.offsetParent; } return y; }
function measure() {
  if (!probe) { probe = el("span", "", "Hg"); probe.style.cssText = "position:absolute;visibility:hidden;line-height:normal;white-space:nowrap"; }
  tops = rows.map(function (r) { return r.el.offsetTop; });
  rows.forEach(function (r) {
    if (r.dots) return;
    r.el.appendChild(probe); r.fmH = probe.offsetHeight || 36; r.el.removeChild(probe);
    r.words.forEach(function (w, i) {
      var left = xIn(w.el), pw = r.words[i - 1], nw = r.words[i + 1], top = yIn(w.el);
      w.plain = w.el.offsetWidth;
      if (w.ch) {                            // glow_of's radius: by the word's drawn width and how long it is held
        var hold_ = clamp((w.e - w.s - .18) / 1.1), lenf_ = clamp((w.plain / Math.max(1, r.fmH) - .35) / 3.4);
        w.el.style.setProperty("--r", Math.max(1, Math.min(26, Math.round(r.fmH * (.055 + .13 * lenf_) * (.45 + .55 * hold_)))) + "px");
      }
      // the room a held word may spread into: half the gap to each neighbour, none past its row's start
      w.gapL = pw && yIn(pw.el) === top ? (left - xIn(pw.el) - pw.el.offsetWidth) / 2 : 0;
      w.gapR = nw && yIn(nw.el) === top ? (xIn(nw.el) - left - w.plain) / 2 : 1e9;
      w.sy.forEach(function (g) {
        g.w = g.el.offsetWidth; g.x = xIn(g.el) - left; g.p = null;
        if (g.ch) g.ch.forEach(function (c) {
          c.x = xIn(c.el) - left; c.sx = c.x - g.x; c.w = c.el.offsetWidth;
          c.pad = parseFloat(getComputedStyle(c.ink).paddingLeft) || 0;   // its fill is placed from its padding
          c.arrive = g.s + (g.e - g.s) * (c.sx / Math.max(1e-6, g.w));   // a letter sets off when the fill reaches it
        });
      });
    });
  });
  place(false);
}
// The column moves as one (a single write); only the lines near the sung one are moved back by
// the same step and let go one after another, which is the wave. Far lines keep no layer or blur.
var NEAR_UP = 3, NEAR_DOWN = 10, lastY = null, near = [];
function blurs() {
  var at = rows[Math.max(0, anchor)];
  near.forEach(function (r) {
    var d = r.on ? 0 : Math.abs(r.lvl - (at ? at.lvl : 0));
    var b = follow ? Math.min(3.2, d * .75) : 0;
    if (b !== r.blur) { r.blur = b; r.el.style.filter = b ? "blur(" + b.toFixed(2) + "px)" : ""; }
  });
}
function place(animate) {
  if (!rows.length) return;
  var box = $("lyr"), h = $("lyrv").clientHeight, i0 = Math.max(0, anchor);
  var y = h * .26 - (tops[i0] || 0) + userOff, dy = lastY == null ? 0 : y - lastY;
  lastY = y;
  box.style.transform = "translateY(" + y.toFixed(1) + "px)";
  var now_ = [];
  for (var i = Math.max(0, i0 - NEAR_UP); i <= Math.min(rows.length - 1, i0 + NEAR_DOWN); i++) now_.push(rows[i]);
  near.forEach(function (r) { if (now_.indexOf(r) < 0) { r.blur = 0; r.el.style.filter = ""; r.el.style.transition = ""; r.el.style.transform = ""; r.el.classList.remove("nr"); } });
  near = now_;
  near.forEach(function (r) { r.el.classList.add("nr"); });
  blurs();
  var wave = animate && follow && Math.abs(dy) > 1 && Math.abs(dy) < h;
  if (!wave) return;
  // the credits ride the wave as one more line after the last, rather than jumping with the column
  var cred = box.querySelector(".cred"), cd = rows.length - i0;
  if (cred && cd <= NEAR_DOWN + 1) { cred.style.transition = "none"; cred.style.transform = "translateY(" + (-dy).toFixed(1) + "px)"; }
  else cred = null;
  near.forEach(function (r) {
    r.el.style.transition = "none";
    r.el.style.transform = "translateY(" + (-dy).toFixed(1) + "px)";
  });
  box.offsetHeight;                          // the moved-back places take before they are let go
  near.forEach(function (r) {
    var d = rows.indexOf(r) - i0;
    r.el.style.transition = "";
    r.el.style.transitionDelay = d >= -1 ? Math.min(420, (d + 1) * 48) + "ms" : "0ms";
    r.el.style.transform = "";
  });
  if (cred) {
    cred.style.transition = "";
    cred.style.transitionDelay = Math.min(420, (cd + 1) * 48) + "ms";
    cred.style.transform = "";
  }
}
var moved = 0;
// Dragging the words, with a flick carried on and slowed as a phone's own lists do: the
// finger's speed over its last 100 ms, losing 0.2 % a millisecond, held to the song's ends.
(function () {
  var v = $("lyrv"), y0 = 0, base = 0, down = false, trail = [], speed = 0, last = 0, flung = false;
  function bounds(x) {
    // as far as the credits under the last line, when there are any
    var cr = $("lyr").querySelector(".cred"), end = Math.max(tops[tops.length - 1] || 0, cr ? cr.offsetTop + cr.offsetHeight * .5 : 0);
    var i0 = Math.max(0, anchor), lo = (tops[i0] || 0) - end, hi = (tops[i0] || 0) - (tops[0] || 0);
    return Math.max(lo, Math.min(hi, x));
  }
  function glide(t) {
    if (!speed || follow) { speed = 0; return; }
    var dt = Math.min(50, t - last); last = t;
    var to = bounds(userOff + speed * dt);
    if (to !== userOff + speed * dt) speed = 0;              // an end of the song stops it
    userOff = to; speed *= Math.pow(.998, dt); idle = Date.now(); place(false);
    if (Math.abs(speed) < .02) speed = 0;
    if (speed) requestAnimationFrame(glide);
  }
  v.addEventListener("pointerdown", function (e) {
    if (!rows.length) return;
    flung = !!speed; speed = 0;                              // a touch catches a glide, and is no tap on a line
    down = true; moved = flung ? 99 : 0; y0 = e.clientY; base = userOff; trail = [[e.timeStamp, e.clientY]];
  });
  v.addEventListener("pointermove", function (e) {
    if (!down) return;
    trail.push([e.timeStamp, e.clientY]);
    while (trail.length > 2 && e.timeStamp - trail[0][0] > 100) trail.shift();
    moved = Math.max(moved, Math.abs(e.clientY - y0));
    if (moved < 8) return;
    follow = false; userOff = bounds(base + e.clientY - y0); idle = Date.now(); place(false);
    $("back").classList.add("on");
  });
  function up(e) {
    if (!down) return;
    down = false; idle = Date.now();
    var a = trail[0], b = trail[trail.length - 1];
    if (moved >= 8 && a && b && b[0] - a[0] > 0 && e.timeStamp - b[0] < 80) {
      speed = (b[1] - a[1]) / (b[0] - a[0]);
      if (Math.abs(speed) > .15) { last = performance.now(); requestAnimationFrame(glide); } else speed = 0;
    }
  }
  v.addEventListener("pointerup", up); v.addEventListener("pointercancel", up);
  v.addEventListener("wheel", function (e) {
    if (!rows.length) return;
    speed = 0; follow = false; userOff = bounds(userOff - e.deltaY); idle = Date.now(); place(false); $("back").classList.add("on");
  }, { passive: true });
  $("back").onclick = function (e) { e.stopPropagation(); speed = 0; follow = true; userOff = 0; $("back").classList.remove("on"); place(true); };
})();
// A held word, letter by letter, on amll's schedule (renderers.Amll.emph_of): each letter grows
// and glows on a bezier from when the fill reaches it, and bobs on a sin² float; the word is
// spaced for one shared scale ("room") outward from its middle.
function emph(w, t, last, fmH) {
  var s = w.s, e = w.e, hf = e - s, n = w.ch.length;
  if (!n || (t >= e && !(fx[2] > 0))) return null;
  var du = Math.max(1, hf), amount = du / 2;
  amount = (amount > 1 ? Math.sqrt(amount) : amount * amount * amount) * .6;
  var hold = clamp((hf - .18) / 1.1), lenf = clamp((w.plain / Math.max(1, fmH) - .35) / 3.4);
  var radius = Math.max(1, Math.min(26, Math.round(fmH * (.055 + .13 * lenf) * (.45 + .55 * hold))));
  var lit = hold * (.62 + .38 * lenf);
  if (last) { amount *= 1.6; lit *= 1.5; du *= 1.2; }
  var reach = Math.min(1, hf);
  amount = Math.min(1.2, amount) * fx[0] * reach;
  lit = Math.min(1, lit) * (fx[4] + fx[5]);
  var em = fmH * .83, linger = clamp(fx[2]), tail = Math.min(.6, Math.max(.3, .3 * hf));
  var end = hf + tail; end += (Math.max(end, 1.8 * du) - end) * linger;
  var offs = w.ch.map(function (c) { return Math.max(0, c.arrive - s); });
  var leans = offs.map(function (o, i) { return i ? Math.min(.6, Math.max(0, o - offs[i - 1])) : 0; });
  var lens = offs.map(function (o) { return Math.max(.15, Math.min(du, (end - o + LEAD) / 1.4)); });
  var floats = offs.map(function (o, i) { return Math.max(.15, Math.min(du, (end - o + leans[i] + LEAD) / 1.4)); });
  if (n > 1) {
    var past = end + tail + LEAD, l0 = lens[0], f0 = floats[0];
    lens = lens.map(function (ln, i) { return Math.max(ln, Math.min(du, l0, (past - offs[i]) / 1.4)); });
    floats = floats.map(function (fl, i) { return Math.max(fl, Math.min(du, f0, (past - offs[i] + leans[i]) / 1.4)); });
  }
  var swell = em * .05 * Math.min(1, fx[1]) * Math.max(0, fx[0]) * reach, heldUp = linger <= 0, down = 1;
  if (heldUp) { var ww = Math.max(1e-3, hf * .6); down = 1 - BOUT(clamp((t - (e - ww)) / ww)); }
  var parts = [], alive = false;
  for (var i = 0; i < n; i++) {
    var de = s + offs[i], k, r = clamp((t - de) / lens[i]);
    k = heldUp ? (r > 0 ? BIN(Math.min(1, r / .5)) : 0) * down : empEase(r);
    var kg = empEase(clamp((t - de) / (lens[i] * .4)));
    var x = (t - (de - leans[i] - LEAD)) / (floats[i] * 1.4);
    if (heldUp) { x = Math.min(x, .5); kg *= down; }
    var up = x > 0 && x < 1 ? Math.pow(Math.sin(Math.PI * x), 2) * (swell + .025 * amount * em) * (heldUp ? down : 1) : 0;
    if (k > 1e-3 || up > .01) alive = true;
    parts.push({ up: up, sc: 1 + k * .1 * amount, g: kg * lit });
  }
  var until = s, t0 = s - LEAD, p0 = s + offs[0] + lens[0] * .5, p1 = Math.max(p0, s + offs[n - 1] + lens[n - 1] * .5), opens;
  for (i = 0; i < n; i++) until = Math.max(until, s + Math.max(offs[i] + lens[i], offs[i] - leans[i] - LEAD + floats[i] * 1.4));
  if (heldUp) opens = BIN(clamp((t - t0) / Math.max(1e-6, p0 - t0))) * down;
  else if (t < p1) opens = BIN(clamp((t - t0) / Math.max(1e-6, p0 - t0)));
  else opens = 1 - BOUT(clamp((t - p1) / Math.max(1e-6, until - p1)));
  var room = 1 + opens * .1 * amount;
  if (!alive && room - 1 < 1e-5) return null;
  // the word's glow, one envelope: up with its first letter's light, held, down with its last's (the
  // brightest letter of the moment dipped between one letter's peak and the next: a flicker)
  var g0 = s + offs[0] + lens[0] * .2, g1 = s + offs[n - 1] + lens[n - 1] * .2;
  var wg = t < g0 ? parts[0].g : t < g1 ? lit * (heldUp ? down : 1) : parts[n - 1].g;
  return { parts: parts, radius: radius, room: room, wg: wg };
}
function spread(w, got, fmH) {
  // outward from the word's middle: each letter moves by what the letters between it and the middle grew
  var push = fmH * .83 * .1, c = w.ch, n = c.length, centre = w.plain / 2, sh = new Array(n).fill(0);
  var extra = c.map(function (ch, i) { var sc = Math.max(got.parts[i].sc, got.room); return ch.w * sc + (sc - 1) * push - ch.w; });
  var mid = -1;
  for (var i = 0; i < n; i++) if (c[i].x < centre && centre < c[i].x + c[i].w) { mid = i; break; }
  var ir = 0, il = 0, lo, hi;
  if (mid < 0) { hi = n; for (i = 0; i < n; i++) if (c[i].x >= centre) { hi = i; break; } lo = hi - 1; }
  else { ir = il = extra[mid] * .5; lo = mid - 1; hi = mid + 1; }
  for (i = hi; i < n; i++) { sh[i] = ir + extra[i] * .5; ir += extra[i]; }
  for (i = lo; i >= 0; i--) { sh[i] = -(il + extra[i] * .5); il += extra[i]; }
  var oL = 0, oR = 0;
  for (i = 0; i < n; i++) {
    var half = c[i].w * got.parts[i].sc / 2, mid_ = c[i].x + c[i].w / 2 + sh[i];
    oL = Math.max(oL, -(mid_ - half)); oR = Math.max(oR, mid_ + half - w.plain);
  }
  var move = Math.max(0, oL - w.gapL) - Math.max(0, oR - w.gapR);
  if (move) for (i = 0; i < n; i++) sh[i] += move;
  return sh;
}
function sing(t) {
  if (!rows.length) return;
  if (!follow && Date.now() - idle > 4000) { follow = true; userOff = 0; $("back").classList.remove("on"); place(true); }
  var a = -1, flipped = false;
  rows.forEach(function (r, i) {
    var on = t >= r.s - .05 && t < r.e + .25;
    if (r.s <= t + .3 && !(r.f & 2)) a = i;
    var done = t >= r.e + .25;
    if (on !== r.on) {
      r.on = on; r.el.classList.toggle("on", on); flipped = true;
      if (!on) r.words.forEach(function (w) { if (w.ch) w.ch.forEach(function (c) { c.el.style.transform = ""; c.glow.style.opacity = "0"; c.gl = c.tf = ""; }); });
    }
    if (done !== r.done) { r.done = done; r.el.classList.toggle("done", done); }
    if (!on) return;
    if (r.dots) {
      var p = clamp((t - r.s) / Math.max(.1, r.e - r.s));
      for (var k = 0; k < 3; k++) {
        var q = clamp(p * 3 - k);
        r.dots[k].style.setProperty("--o", (.3 + .7 * q).toFixed(3));
        r.dots[k].style.setProperty("--k", (.85 + .2 * q + .06 * Math.sin(t * 4)).toFixed(3));
      }
      return;
    }
    // The light's edge is where the voice is, softened either side as sung_grad does.
    var fmH = r.fmH || 36, soft = Math.max(.75, fmH * .22), full = fmH * .055 * fx[1], cap = 1, lastS = null;
    r.words.forEach(function (w, wi) {
      // amll floats each word over its own length (at least 0.3 s), never past the one before it
      var ws = lastS == null ? w.s : Math.max(w.s, lastS); lastS = ws;
      cap = Math.min(cap, EOUT(clamp((t - ws) / Math.max(.3, w.e - ws))));
      var lift = (cap * full).toFixed(2);
      if (lift !== w.lift) { w.lift = lift; w.el.style.setProperty("--y", "-" + lift + "px"); }
      // the word's light: to the end of the run of reached syllables (Renderer.sung_edge)
      var edge = -soft, open_ = true;
      w.sy.forEach(function (g) {
        var p = clamp((t - g.s) / Math.max(.05, g.e - g.s));
        g.p = p;
        g.edge = p <= 0 ? -soft : p >= 1 ? g.w + soft : p * g.w;
        if (!open_) return;
        if (p <= 0) { open_ = false; return; }
        if (p >= 1) { edge = g.x + g.w + soft; return; }
        edge = g.x + p * g.w; open_ = false;
      });
      if (w.fill) {
        var ea = (edge - soft).toFixed(1);
        if (ea !== w.ea) {
          w.ea = ea;
          w.fill.style.setProperty("--a", ea + "px");
          w.fill.style.setProperty("--b", (edge + soft).toFixed(1) + "px");
        }
      }
      var got = w.ch ? emph(w, t, wi === r.words.length - 1, fmH) : null;
      var mv = !!got || (t > ws && t < ws + Math.max(.3, w.e - ws));
      if (mv !== !!w.mv) { w.mv = mv; w.el.classList.toggle("mv", mv); }
      if (!w.ch) return;
      var sh = got ? spread(w, got, fmH) : null;
      // the glow lights the word as one, on emph's envelope (the letters' mean was faint: each letter
      // glows only while the fill passes it)
      var wg = got ? got.wg : 0;
      var gl = wg > .005 ? Math.min(1, .75 * wg).toFixed(3) : "0";
      w.ch.forEach(function (c, i) {
        var ks = c.ink.style, ed = c.syl.edge - c.sx + c.pad, pt = got ? got.parts[i] : null;
        ks.setProperty("--a", (ed - soft).toFixed(1) + "px");
        ks.setProperty("--b", (ed + soft).toFixed(1) + "px");
        var tf = pt ? "translate(" + sh[i].toFixed(2) + "px," + (-pt.up).toFixed(2) + "px) scale(" + pt.sc.toFixed(4) + ")" : "";
        if (tf !== c.tf) { c.tf = tf; c.el.style.transform = tf; }
        if (gl !== c.gl) { c.gl = gl; c.glow.style.opacity = gl; }
      });
    });
  });
  if (a < 0) a = 0;
  if (a !== anchor) { anchor = a; if (follow) place(true); }
  else if (flipped) blurs();
}

// ---------------------------------------------------------------- queue
function buildQueue() {
  var box = $("qlist"); box.textContent = "";
  if (!que) return;
  $("qsrc").textContent = que.own ? "From Mild Lyrics' queue" : (que.q.length ? "From the player's queue" : "");
  if (!que.q.length) { box.appendChild(el("div", "qe", "Nothing is queued.")); return; }
  que.q.forEach(function (r, i) {
    var row = el("div", "qr" + (r.x ? " x" : ""));
    var c = el("div", "cov");
    if (r.art && r.art.indexOf("https://") === 0) {
      var im = el("img"); im.alt = ""; im.referrerPolicy = "no-referrer"; im.loading = "lazy"; im.src = r.art; c.appendChild(im);
    }
    var tt = el("div", "tt"); tt.appendChild(el("div", "t1", r.t)); tt.appendChild(el("div", "t2", r.a));
    row.appendChild(c); row.appendChild(tt);
    if (r.l) row.appendChild(el("div", "d", clock(r.l)));
    if (!r.x) row.onclick = function () { buzz(); row.classList.add("go"); cmd("jump", i, que.k); };
    box.appendChild(row);
  });
}

// ---------------------------------------------------------------- views
function setMode(m) {
  mode = m;
  document.body.classList.remove("m-now", "m-lyr", "m-que");
  document.body.classList.add("m-" + m);
  $("tlyr").classList.toggle("on", m === "lyr");
  $("tque").classList.toggle("on", m === "que");
  try { localStorage.setItem("ml-remote-view", m); } catch (e) {}
  if (m === "lyr") setTimeout(measure, 460);
  wake();
}
$("tlyr").onclick = function () { buzz(); setMode(mode === "lyr" ? "now" : "lyr"); };
$("tque").onclick = function () { buzz(); setMode(mode === "que" ? "now" : "que"); };
$("teq").onclick = function () {
  if (!st || !st.eq) return;
  buzz(); st.eq.on = !st.eq.on; cmd("eq", st.eq.on ? 1 : 0); draw();   // the next state confirms it
};
$("mini").onclick = function () { setMode("now"); };
// How far ahead this phone shows the lyrics, by feel (its screen, its eyes); kept on the phone.
var lead = 0;
try { lead = Math.max(-1, Math.min(1, parseFloat(localStorage.getItem("ml-remote-lead")) || 0)); } catch (e) {}
function showLead() {
  var ms = Math.round(lead * 1000);
  $("lv").innerHTML = "";
  $("lv").appendChild(document.createTextNode((ms > 0 ? "+" : ms < 0 ? String.fromCharCode(8722) : "") + Math.abs(ms) + " ms"));
  $("lv").appendChild(el("small", "", ms > 0 ? "earlier" : ms < 0 ? "later" : "lyrics"));
}
function nudge(d) {
  lead = Math.max(-1, Math.min(1, Math.round((lead + d) * 1000) / 1000));
  try { localStorage.setItem("ml-remote-lead", String(lead)); } catch (e) {}
  showLead(); buzz();
}
$("lead").onclick = function (e) { e.stopPropagation(); };
$("ldn").onclick = function (e) { e.stopPropagation(); nudge(-.05); };
$("lup").onclick = function (e) { e.stopPropagation(); nudge(.05); };
showLead();
window.addEventListener("resize", function () { if (rows.length) measure(); });
if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () { if (rows.length) measure(); });

// The screen stays on while the lyrics play, as a karaoke screen should.
var lock = null;
function wake() {
  var want = mode === "lyr" && st && st.on && document.visibilityState === "visible";
  try {
    if (want && !lock && navigator.wakeLock) navigator.wakeLock.request("screen").then(function (l) { lock = l; l.addEventListener("release", function () { lock = null; }); }).catch(function () {});
    else if (!want && lock) { lock.release(); lock = null; }
  } catch (e) {}
}
document.addEventListener("visibilitychange", wake);

function frame(ts) {
  var b = Date.now() - performance.now();     // the two clocks' gap, smoothed past Date.now's whole ms
  perfBase = perfBase == null || Math.abs(b - perfBase) > 50 ? b : perfBase + (b - perfBase) * .02;
  frameAt = ts != null ? ts + perfBase : null;
  try { frameTick(); } finally { frameAt = null; }
  requestAnimationFrame(frame);
}
function frameTick() {
  if (st) {
    var p = scrub.held ? scrub.v * (st.len || 0) : where();
    if (!scrub.held) { scrub.set(st.len ? p / st.len : 0); times(p); }
    if (mode === "lyr" && lyr && lyr.k === st.lk) sing(where() - (st.off || 0) + lead);
    if (st.lk && (!lyr || lyr.k !== st.lk) || st.qk && (!que || que.k !== st.qk)) {
      if (Date.now() - lastHi > 10000 && Date.now() - st.got > 3000) { lastHi = Date.now(); cmd("hi"); }
    }
  }
}

// ---------------------------------------------------------------- the room
function cmd(c, x, k) {
  if (!ws || ws.readyState !== 1 || !secret) return;
  var nonce = new Uint8Array(16); crypto.getRandomValues(nonce);
  var msg = { v: 1, c: c, at: Math.round(now() * 1000) / 1000, n: ++sent };
  if (typeof x === "number") msg.x = x;
  if (k) msg.k = k;
  ws.send(seal(secret, new TextEncoder().encode(JSON.stringify(msg)), nonce));
  if (c === "toggle" && st) { st.pos = where(); st.at = now(); st.on = !st.on; draw(); confirm_ = Date.now(); }
}
// The greeting's time is one trip old; the shortest of a few timed round trips says how old.
var canTime = false, asked = [], trips = [];
function timeRoom() { if (canTime && ws && ws.readyState === 1) { asked.push(Date.now()); ws.send("t"); } }
function looked() { return document.visibilityState === "visible"; }
setInterval(function () { if (looked()) timeRoom(); }, 60000);
// A guess shown at a press is checked: no state back within 1.5 s and the state is asked for.
// A socket can die without a close (a phone asleep). The window says something at least every
// 25 s; after 30 s of nothing the room is asked the time, which it answers without the window,
// and 40 s of nothing, or no answer within 3 s of coming back on screen, is a new socket.
// Nobody looking: no new socket until somebody does, or a forgotten tab dials all day.
var heard = 0, confirm_ = 0, askedAt = 0, nudged = 0;
function redial() {
  var old = ws; ws = null;
  if (old) { old.onclose = null; old.onmessage = null; try { old.close(); } catch (e) {} }
  open_();
}
setInterval(function () {
  if (!ws || ws.readyState !== 1 || !looked()) return;
  if (confirm_ && Date.now() - confirm_ > 1500) { confirm_ = 0; cmd("st"); }
  if (Date.now() - heard > 30000 && nudged < heard) { nudged = Date.now(); timeRoom(); }
  if (Date.now() - heard > 40000 || (askedAt && Date.now() - askedAt > 3000 && heard < askedAt)) { askedAt = 0; redial(); }
}, 500);
document.addEventListener("visibilitychange", function () {
  if (!looked()) return;
  if (ws && ws.readyState === 1) { askedAt = Date.now(); heard = askedAt - 1; timeRoom(); cmd("st"); }   // the room answers "t" itself
  else if (!ws || ws.readyState > 1) redial();
});
function inflate(b) {
  return new Response(new Blob([b]).stream().pipeThrough(new DecompressionStream("deflate"))).text();
}
// The window's lyric face, by name, through this Worker (/f), so Google never sees the phone;
// a face Google does not have falls back to the phone's own.
var face = "", fxKey = "";
function look(o) {
  var f = Array.isArray(o.font) ? o.font : null, key = f ? f[0] + "/" + f[1] : "";
  if (f && key !== face) {
    face = key;
    var fam = String(f[0] || ""), w = Math.max(100, Math.min(900, +f[1] || 900)), root = document.documentElement.style;
    root.setProperty("--lw", String(w));
    if (fam) {
      root.setProperty("--lf", JSON.stringify(fam));
      var ln = document.createElement("link"); ln.rel = "stylesheet";
      ln.href = "/f?w=" + w + "&family=" + encodeURIComponent(fam);
      ln.onerror = function () { ln.remove(); };
      ln.onload = function () { document.fonts.load(w + " 30px " + JSON.stringify(fam)).then(function () { if (rows.length) measure(); }, function () {}); };
      document.head.appendChild(ln);
    }
  }
  if (Array.isArray(o.fx) && o.fx.length >= 6) {
    var k = o.fx.join(",");
    if (k !== fxKey) { fxKey = k; fx = o.fx.map(Number); if (lyr) buildLyrics(); }
  }
}
function got(o) {
  if (!o || o.v !== 1 || o.r !== 1) return;
  if (o.bye) { st = null; shown(false); say("Switch it on again in Mild Lyrics to carry on.", "The remote was switched off"); return; }
  if (o.lyr) { lyr = o.lyr; buildLyrics(); return; }
  if (o.que) { que = o.que; buildQueue(); return; }
  var song = !st || st.k !== o.k;
  look(o);
  var was = st && !song && st.on && o.on ? where() : null;
  o.got = Date.now(); st = o; confirm_ = 0; eased(was); say(""); shown(true); draw();
  if (song && st.lk && (!lyr || lyr.k !== st.lk)) { $("lyr").textContent = ""; rows = []; }
}
function open_() {
  var room = hex(derive(secret, "room", 16));
  ws = new WebSocket((location.protocol === "http:" ? "ws://" : "wss://") + location.host + "/listen/" + room + "?as=ctl");
  ws.binaryType = "arraybuffer"; heard = Date.now();
  ws.onmessage = function (e) {
    heard = Date.now();
    if (typeof e.data === "string") {
      var m = {}; try { m = JSON.parse(e.data); } catch (x) {}
      if (m.t === "you") {
        off = m.now / 1000 - Date.now() / 1000; tries = 0; if (!st) say("Waiting for Mild Lyrics…", "Connected");
        canTime = m.clock === true; asked = []; trips = [];
        if (canTime) for (var i = 0; i < 5; i++) setTimeout(timeRoom, 200 + i * 300);
      }
      if (m.t === "now" && asked.length) {      // the room stamped it as the ask arrived: half the round trip ago
        var s0 = asked.shift(), b = Date.now();
        trips.push([b - s0, m.now / 1000 - (s0 + b) / 2000]); trips = trips.slice(-8);
        var was_ = st && st.on ? where() : null;
        off = trips.reduce(function (a, c) { return c[0] < a[0] ? c : a; })[1];
        if (was_ != null) eased(was_);
      }
      if (m.t === "gone") { st = null; shown(false); say("Mild Lyrics closed the remote, or went offline.", "Disconnected"); }
      return;
    }
    var raw = unseal(secret, new Uint8Array(e.data));
    if (!raw) return;
    if (raw[0] === 90) {                       // "Z": deflated lyrics or queue, padded
      if (!window.DecompressionStream) return;
      var n = (raw[1] << 16) | (raw[2] << 8) | raw[3];
      inflate(raw.subarray(4, 4 + n)).then(function (s) { got(JSON.parse(s)); }).catch(function () {});
      return;
    }
    var o = null; try { o = JSON.parse(new TextDecoder().decode(raw)); } catch (x) {}
    got(o);
  };
  ws.onclose = function (e) {
    if (e.code === 4029) { shown(false); say("Reload the page to connect again.", "Too many presses at once"); return; }
    if (!looked()) return;                   // coming back on screen dials
    if (++tries > 8) { shown(false); say("Reload the page to try again.", "Could not reach Mild Lyrics"); return; }
    say(st ? "" : "Connecting again…"); setTimeout(open_, Math.min(15000, 1000 * tries));
  };
}
if (!/^[A-Za-z0-9_-]{43}$/.test(code)) {
  say("Open the link Mild Lyrics shows, or scan its code.", "No remote code in this link");
} else {
  secret = b64(code);
  say("Connecting…");
  // The press bubble is ours, not :active: a quick second tap on Android can leave :active on.
  ["play", "prev", "next", "ldn", "lup"].forEach(function (id) {
    var b = $(id), t = 0;
    function off() { clearTimeout(t); b.classList.remove("pr"); }
    b.addEventListener("pointerdown", function () { b.classList.add("pr"); clearTimeout(t); t = setTimeout(off, 600); });
    ["pointerup", "pointercancel", "pointerleave", "blur"].forEach(function (ev) { b.addEventListener(ev, function () { setTimeout(off, 90); }); });
  });
  $("play").onclick = function () { buzz(); cmd("toggle"); };
  $("prev").onclick = function () { buzz(); cmd("prev"); };
  $("next").onclick = function () { buzz(); cmd("next"); };
  try { var m0 = localStorage.getItem("ml-remote-view"); if (m0 === "lyr" || m0 === "que") setMode(m0); } catch (e) {}
  requestAnimationFrame(frame);
  open_();
}
</script></body></html>`;

const LISTEN_PAGE = `<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Listen along · Mild Lyrics</title>
<style>
:root{--bg:#f6f5f8;--card:#fff;--ink:#1b1a1f;--dim:#6b6874;--line:#e3e1e8;--acc:#5b4bdb;--on:#fff}
@media (prefers-color-scheme:dark){:root{--bg:#121116;--card:#1c1b22;--ink:#f1f0f5;--dim:#a3a0ad;--line:#2d2b35;--acc:#8b7dff;--on:#121116}}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);color:var(--ink);
font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;padding:16px}
main{max-width:440px;width:100%;background:var(--card);border:1px solid var(--line);border-radius:16px;padding:28px}
h1{font-size:22px;margin:0 0 6px}p{margin:0 0 14px;color:var(--dim)}
a.btn,button{display:inline-block;font:inherit;font-weight:600;border-radius:10px;padding:10px 16px;cursor:pointer;text-decoration:none}
a.btn{background:var(--acc);color:var(--on);border:0}
button{background:transparent;color:var(--ink);border:1px solid var(--line)}
.row{display:flex;gap:8px;align-items:center;margin:0 0 14px}
code{flex:1;min-width:0;word-break:break-all;font-size:13px;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px}
a{color:var(--acc)}.low{margin:0;font-size:13px}.low a{color:var(--dim)}
</style></head><body><main>
<h1>Listen along</h1>
<p id="say">Opening Mild Lyrics… Their songs play in your own Spotify, in step with theirs.</p>
<div id="has"><p><a class="btn" id="open" href="#">Open in Mild Lyrics</a></p>
<p>Nothing opened? Copy the invite, then in Mild Lyrics open <b>Settings ▸ Listen along ▸ Paste invite</b>.</p>
<div class="row"><code id="code"></code><button id="copy" type="button">Copy</button></div></div>
<p>No Mild Lyrics yet? <a href="${REPO}">Get it here</a>.</p>
<p class="low"><a href="/privacy">Privacy</a></p>
</main><script>
const c = location.hash.slice(1), has = document.getElementById("has");
if (!/^[A-Za-z0-9_-]{43}$/.test(c)) {
  has.hidden = true;
  document.getElementById("say").textContent = "This link has no listen-along invite in it.";
} else {
  const inv = "ml-listen:" + c, go = "mild-lyrics://listen/" + c;
  document.getElementById("code").textContent = inv;
  document.getElementById("open").href = go;
  document.getElementById("copy").onclick = (e) => navigator.clipboard.writeText(inv)
    .then(() => { e.target.textContent = "Copied"; });
  // Opened once, by the click: a reload or a restored tab must not join again.
  const nav = (performance.getEntriesByType("navigation")[0] || {}).type || "navigate";
  history.replaceState(null, "", location.pathname);
  if (nav === "navigate") location.href = go;
}
</script></body></html>`;

// Mild Connect's pairing link, as the computer's QR code shows it: /c#<code>. The
// code is after "#", so it never reaches this Worker. A phone's camera opens
// this page, which hands the code to the Mild Lyrics app.
const CONNECT_PAGE = `<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Mild Connect · Mild Lyrics</title>
<style>
:root{--bg:#f6f5f8;--card:#fff;--ink:#1b1a1f;--dim:#6b6874;--line:#e3e1e8;--acc:#5b4bdb;--on:#fff}
@media (prefers-color-scheme:dark){:root{--bg:#121116;--card:#1c1b22;--ink:#f1f0f5;--dim:#a3a0ad;--line:#2d2b35;--acc:#8b7dff;--on:#121116}}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);color:var(--ink);
font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;padding:16px}
main{max-width:440px;width:100%;background:var(--card);border:1px solid var(--line);border-radius:16px;padding:28px}
h1{font-size:22px;margin:0 0 6px}p{margin:0 0 14px;color:var(--dim)}
a.btn,button{display:inline-block;font:inherit;font-weight:600;border-radius:10px;padding:10px 16px;cursor:pointer;text-decoration:none}
a.btn{background:var(--acc);color:var(--on);border:0}
button{background:transparent;color:var(--ink);border:1px solid var(--line)}
.row{display:flex;gap:8px;align-items:center;margin:0 0 14px}
code{flex:1;min-width:0;word-break:break-all;font-size:13px;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px}
a{color:var(--acc)}.low{margin:0;font-size:13px}.low a{color:var(--dim)}
</style></head><body><main>
<h1>Mild Connect</h1>
<p id="say">Opening Mild Lyrics to pair this phone…</p>
<div id="has"><p><a class="btn" id="open" href="#">Open in Mild Lyrics</a></p>
<p>Nothing opened? Copy the code, then in Mild Lyrics open <b>Settings ▸ Mild Connect ▸ Paste</b>.</p>
<div class="row"><code id="code"></code><button id="copy" type="button">Copy</button></div></div>
<p>No Mild Lyrics yet? <a href="${REPO}">Get it here</a>.</p>
<p class="low"><a href="/privacy">Privacy</a></p>
</main><script>
const c = location.hash.slice(1), has = document.getElementById("has");
if (!/^[A-Za-z0-9_-]{43}$/.test(c)) {
  has.hidden = true;
  document.getElementById("say").textContent = "This link has no Mild Connect code in it.";
} else {
  const code = "ml-connect:" + c;
  const go = /Android/i.test(navigator.userAgent)
    ? "intent://connect/" + c + "#Intent;scheme=mild-lyrics;package=com.mildlyrics;end"
    : "mild-lyrics://connect/" + c;
  document.getElementById("code").textContent = code;
  document.getElementById("open").href = go;
  document.getElementById("copy").onclick = (e) => navigator.clipboard.writeText(code)
    .then(() => { e.target.textContent = "Copied"; });
  // Opened once: a reload or a restored tab does not ask again, and the code leaves the address.
  const nav = (performance.getEntriesByType("navigation")[0] || {}).type || "navigate";
  history.replaceState(null, "", location.pathname);
  if (nav === "navigate") location.href = go;
}
</script></body></html>`;

export class Listen {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.rate = { t: 0, n: 0 };     // the sharer's, in memory only
    this.asks = { t: 0, n: 0 };     // the listeners' suggestions, all together
  }

  async fetch(req) {
    const url = new URL(req.url);
    const as = url.searchParams.get("as");
    // "ctl" is the phone remote: it hears the state as a listener does, and its
    // (sealed) commands go to the sharer more often than a listener's suggestions may.
    if (as !== "host" && as !== "hear" && as !== "ctl") return say(400, "as=host, as=hear or as=ctl");
    if (this.ctx.getWebSockets().length >= LISTEN_MAX) return say(429, "this one is full");
    if (as === "host") {
      const k = url.searchParams.get("k") || "";
      if (!KEY.test(k)) return say(400, "no host key");
      const hash = await keyOf(k);
      const kept = await this.ctx.storage.get("host");
      if (kept && kept !== hash) return say(403, "somebody else is sharing here");
      if (!kept) await this.ctx.storage.put("host", hash);
      for (const old of this.ctx.getWebSockets("host")) {
        try { old.close(4000, "the sharer connected again"); } catch (e) {}
      }
    }
    const [client, server] = Object.values(new WebSocketPair());
    this.ctx.acceptWebSocket(server, [as === "ctl" ? "hear" : as]);
    server.serializeAttachment({ as });
    // clock: the sharer and the remote may send "t" and hear the room's time back, to set
    // their clocks by the round trip rather than by this one-way greeting.
    server.send(JSON.stringify({ t: "you", now: Date.now(), n: this._heard(), ask: true, ctl: true, clock: true }));
    if (as !== "host") {
      const host = this.ctx.getWebSockets("host")[0];
      const s = host && (host.deserializeAttachment() || {}).s;
      if (s) server.send(s);
      this._count();
    }
    return new Response(null, { status: 101, webSocket: client });
  }

  _heard() {
    return this.ctx.getWebSockets("hear").length;
  }

  // The sharer hears how many are listening; free, it goes out.
  _count(gone) {
    const n = this.ctx.getWebSockets("hear").filter((w) => w !== gone).length;
    for (const h of this.ctx.getWebSockets("host")) {
      try { h.send(JSON.stringify({ t: "n", n })); } catch (e) {}
    }
  }

  async webSocketMessage(ws, msg) {
    const me = ws.deserializeAttachment() || {};
    if (me.as !== "host") {
      // A listener says one thing: a song for the sharer's queue, sealed like a state,
      // so this room cannot read it. Small and seldom, or it is a flood: every message
      // in is counted.
      const now = Date.now();
      if (me.as === "ctl") {
        const fresh = !me.t || now - me.t > FLOOD_WINDOW;
        const n = fresh ? 1 : (me.n || 0) + 1;
        if ((typeof msg === "string" && msg !== "t") || (typeof msg !== "string" && msg.byteLength > ASK_MAX)
            || n > CTL_FLOOD) {
          try { ws.close(FLOOD_CODE, "far more presses than a remote makes"); } catch (e) {}
          return;
        }
        ws.serializeAttachment({ as: "ctl", t: fresh ? now : me.t, n });
        if (msg === "t") {
          try { ws.send(JSON.stringify({ t: "now", now })); } catch (e) {}
          return;
        }
        for (const h of this.ctx.getWebSockets("host")) {
          try { h.send(msg); } catch (e) {}
        }
        return;
      }
      if (typeof msg === "string" || msg.byteLength > ASK_MAX || (me.t && now - me.t < ASK_GAP)) {
        try { ws.close(FLOOD_CODE, "listeners send a suggestion now and then, no more"); } catch (e) {}
        return;
      }
      ws.serializeAttachment({ as: "hear", t: now });
      if (now - this.asks.t > FLOOD_WINDOW) this.asks = { t: now, n: 0 };
      if (++this.asks.n > ASK_ROOM) return;
      for (const h of this.ctx.getWebSockets("host")) {
        try { h.send(msg); } catch (e) {}
      }
      return;
    }
    if ((typeof msg === "string" && msg !== "t") || (typeof msg !== "string" && msg.byteLength > EXTRA_MAX)) return;
    const now = Date.now();
    if (now - this.rate.t > FLOOD_WINDOW) this.rate = { t: now, n: 0 };
    if (++this.rate.n > LISTEN_FLOOD) {
      try { ws.close(FLOOD_CODE, "far more traffic than sharing needs"); } catch (e) {}
      return;
    }
    if (msg === "t") {
      try { ws.send(JSON.stringify({ t: "now", now })); } catch (e) {}
      return;
    }
    // Only a state is kept for whoever joins next; a larger message (the remote's lyrics or
    // queue, padded past STATE_MAX to say so) goes out once.
    if (msg.byteLength <= STATE_MAX) ws.serializeAttachment({ as: "host", s: msg });
    for (const w of this.ctx.getWebSockets("hear")) {
      try { w.send(msg); } catch (e) {}
    }
  }

  async webSocketClose(ws, code, reason) {
    try { ws.close(1000, "bye"); } catch (e) {}
    await this._left(ws);
  }

  async webSocketError(ws) {
    await this._left(ws);
  }

  async _left(ws) {
    const me = ws.deserializeAttachment() || {};
    if (me.as === "host") {
      if (!this.ctx.getWebSockets("host").some((h) => h !== ws)) {
        for (const w of this.ctx.getWebSockets("hear")) {
          try { w.send(JSON.stringify({ t: "gone" })); } catch (e) {}
        }
      }
    } else {
      this._count(ws);
    }
    if (this.ctx.getWebSockets().every((w) => w === ws)) {
      await this.ctx.storage.deleteAll();
    }
  }
}

// ---------------------------------------------------------------- connect
// Mild Connect: one person's paired phones and computers, one player between
// them. Used only for the devices the local network does not reach. Every
// device is equal: what one sends goes to all the others. A message is one
// plain byte, 1 for a state (kept, for whoever joins next) or 0 for anything
// else (passed on once), then sealed bytes this room cannot read. The room's
// name is a hash of the devices' key, which it never sees.
export class Connect {
  constructor(ctx, env) {
    this.ctx = ctx;
  }

  async fetch(req) {
    const url = new URL(req.url);
    const d = url.searchParams.get("d") || "";
    if (!DEVICE.test(d)) return say(400, "no device");
    for (const old of this.ctx.getWebSockets(d)) {
      try { old.close(4000, "this device connected again"); } catch (e) {}
    }
    if (this.ctx.getWebSockets().filter((w) => (w.deserializeAttachment() || {}).d !== d).length >= CONNECT_MAX) {
      return say(429, "this one is full");
    }
    const [client, server] = Object.values(new WebSocketPair());
    this.ctx.acceptWebSocket(server, [d]);
    server.serializeAttachment({ d, t: 0, n: 0 });
    const others = this._others(server, d);
    server.send(JSON.stringify({ t: "you", now: Date.now(), n: others.length, clock: true }));
    for (const w of others) {
      const s = (w.deserializeAttachment() || {}).s;
      if (s) { try { server.send(s); } catch (e) {} }
    }
    this._count();
    return new Response(null, { status: 101, webSocket: client });
  }

  _others(ws, d) {
    return this.ctx.getWebSockets().filter((w) => w !== ws && (w.deserializeAttachment() || {}).d !== d);
  }

  // Every device hears how many others are here; free, it goes out.
  _count(gone) {
    const all = this.ctx.getWebSockets().filter((w) => w !== gone);
    for (const w of all) {
      try { w.send(JSON.stringify({ t: "n", n: all.length - 1 })); } catch (e) {}
    }
  }

  async webSocketMessage(ws, msg) {
    const me = ws.deserializeAttachment() || {};
    const now = Date.now();
    const fresh = !me.t || now - me.t > FLOOD_WINDOW;
    const n = fresh ? 1 : (me.n || 0) + 1;
    if (n > CONNECT_FLOOD) {
      try { ws.close(FLOOD_CODE, "far more than a player sends"); } catch (e) {}
      return;
    }
    const keep = { d: me.d, t: fresh ? now : me.t, n, s: me.s };
    if (typeof msg === "string") {
      ws.serializeAttachment(keep);
      if (msg === "t") { try { ws.send(JSON.stringify({ t: "now", now })); } catch (e) {} }
      return;
    }
    if (msg.byteLength < 34 || msg.byteLength > EXTRA_MAX) { ws.serializeAttachment(keep); return; }
    if (new Uint8Array(msg)[0] === 1 && msg.byteLength <= STATE_MAX) keep.s = msg;
    ws.serializeAttachment(keep);
    for (const w of this._others(ws, me.d)) {
      try { w.send(msg); } catch (e) {}
    }
  }

  async webSocketClose(ws, code, reason) {
    try { ws.close(1000, "bye"); } catch (e) {}
    this._count(ws);
  }

  async webSocketError(ws) {
    this._count(ws);
  }
}

// ----------------------------------------------------------------- splits
async function splits(req, env, lang, lock) {
  const obj = env.SPLITS.get(env.SPLITS.idFromName(lang));
  if (req.method === "GET" || req.method === "HEAD") {
    if (lock) return say(405, "POST");
    return obj.fetch("https://splits/", { headers: {
      "if-none-match": req.headers.get("if-none-match") || "" } });
  }
  if (req.method !== "POST") return say(405, "GET or POST");
  if (Number(req.headers.get("content-length") || 0) > SPLIT_BODY) return say(413, "too big");
  let body;
  try {
    body = await req.json();
  } catch (e) {
    return say(400, "send JSON");
  }
  if (lock) {
    const want = env.SPLITS_OWNER || "";
    if (!want) return say(503, "no owner is set for this dictionary");
    const got = (req.headers.get("x-owner-hash") || "").toLowerCase();
    if (!(await same(got, await sha256hex(want)))) return say(403, "not the owner");
    return obj.fetch("https://splits/lock", { method: "POST", body: JSON.stringify({
      word: body.word, words: body.words, lock: Boolean(body.lock) }) });
  }
  const ip = req.headers.get("cf-connecting-ip") || "";
  return obj.fetch("https://splits/", { method: "POST", body: JSON.stringify({
    word: body.word, ways: body.ways, entries: body.entries, ip }) });
}

async function sha256hex(text) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

// Compared in constant time, so the owner secret cannot be found a letter at a time.
async function same(a, b) {
  const [x, y] = await Promise.all([a, b].map((s) => crypto.subtle.digest(
    "SHA-256", new TextEncoder().encode(s))));
  return crypto.subtle.timingSafeEqual(x, y);
}

// One language's words, and how each is cut.
export class Splits {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.sql = ctx.storage.sql;
    this.sql.exec("CREATE TABLE IF NOT EXISTS w (word TEXT PRIMARY KEY,"
                  + " ways TEXT NOT NULL, locked INTEGER NOT NULL DEFAULT 0)");
    this.sql.exec("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v INTEGER NOT NULL)");
    this.sql.exec("CREATE TABLE IF NOT EXISTS seen (k TEXT PRIMARY KEY,"
                  + " day INTEGER NOT NULL, n INTEGER NOT NULL)");
    dayTables(this.sql);
    this.body = null;            // the GET answer, until the next write
  }

  async alarm() { dayForget(this.sql); }

  version() {
    const r = this.sql.exec("SELECT v FROM meta WHERE k = 'v'").toArray();
    return r.length ? r[0].v : 0;
  }

  bump() {
    this.sql.exec("INSERT INTO meta (k, v) VALUES ('v', 1) "
                  + "ON CONFLICT(k) DO UPDATE SET v = v + 1");
    this.body = null;
  }

  async fetch(req) {
    const url = new URL(req.url);
    if (req.method === "GET") {
      const tag = `"v${this.version()}"`;
      const headers = { etag: tag, "cache-control": "no-cache",
                        "content-type": "application/json; charset=utf-8" };
      if (req.headers.get("if-none-match") === tag) {
        return new Response(null, { status: 304, headers });
      }
      if (this.body === null) {
        const words = {};
        for (const r of this.sql.exec("SELECT word, ways, locked FROM w")) {
          words[r.word] = { ways: JSON.parse(r.ways), locked: Boolean(r.locked) };
        }
        this.body = JSON.stringify({ v: this.version(), words });
      }
      return new Response(this.body, { headers });
    }
    const body = await req.json();
    const batch = Array.isArray(body.entries) || Array.isArray(body.words);
    let changed = false;
    const out = { done: [], same: [], refused: {} };
    const tell = (word, code, text) => {
      if (code === 200) out.done.push(word);
      else if (code === 204) out.same.push(word);
      else out.refused[String(word)] = text;
      return [code, text];
    };
    let last = [400, "nothing asked"];
    if (url.pathname === "/lock") {
      const words = batch ? body.words : [body.word];
      if (words.length > SPLIT_BATCH) return say(413, "too many at once");
      for (const word of words) {
        if (typeof word !== "string" || !SPLIT_WORD.test(word)) {
          last = tell(word, 400, "not a word");
          continue;
        }
        const row = this.sql.exec("SELECT locked FROM w WHERE word = ?", word).toArray();
        if (!row.length) {
          last = tell(word, 404, "no entry to lock");
        } else if (Boolean(row[0].locked) === Boolean(body.lock)) {
          last = tell(word, 204, "already");
        } else {
          this.sql.exec("UPDATE w SET locked = ? WHERE word = ?", body.lock ? 1 : 0, word);
          changed = true;
          last = tell(word, 200, body.lock ? "locked" : "unlocked");
        }
      }
    } else {
      const entries = batch ? body.entries : [{ word: body.word, ways: body.ways }];
      if (entries.length > SPLIT_BATCH) return say(413, "too many at once");
      const day = Math.floor(Date.now() / 86400000);
      const who = await dayWho(this.ctx, body.ip);
      const had = this.sql.exec("SELECT n FROM seen WHERE k = ?", who).toArray();
      let left = SPLIT_PER_DAY - (had.length ? had[0].n : 0);
      let spent = 0;
      for (const e of entries) {
        const r = this.put(e || {}, left - spent);
        if (r[0] === 200) spent += 1;
        changed = changed || r[0] === 200;
        last = tell((e || {}).word, r[0], r[1]);
      }
      if (spent) {
        this.sql.exec("INSERT INTO seen (k, day, n) VALUES (?, ?, ?) "
                      + "ON CONFLICT(k) DO UPDATE SET n = n + ?", who, day, spent, spent);
      }
    }
    if (changed) this.bump();
    if (batch) return Response.json(out);
    return say(last[0] === 204 ? 200 : last[0], last[1]);
  }

  // One word's write: [200, ...] done, [204, ...] already so, else refused.
  put({ word, ways }, left) {
    if (typeof word !== "string" || !SPLIT_WORD.test(word)) return [400, "not a word"];
    if (!Array.isArray(ways) || ways.length > SPLIT_WAYS) return [400, "bad ways"];
    const keep = [];
    for (const way of ways) {
      if (!Array.isArray(way) || !way.length || way.length > SPLIT_PIECES
          || !way.every((b) => typeof b === "string" && b.length)
          || way.join("") !== word) return [400, "a way does not spell the word"];
      if (!keep.some((k) => k.join("|") === way.join("|"))) keep.push(way);
    }
    const row = this.sql.exec("SELECT ways, locked FROM w WHERE word = ?", word).toArray();
    const now = row.length ? row[0].ways : null;
    if ((keep.length ? JSON.stringify(keep) : null) === now) return [204, "unchanged"];
    if (row.length && row[0].locked) return [423, "locked"];
    if (left <= 0) return [429, "enough for today"];
    if (!keep.length) {
      this.sql.exec("DELETE FROM w WHERE word = ?", word);
    } else {
      this.sql.exec("INSERT INTO w (word, ways) VALUES (?, ?) "
                    + "ON CONFLICT(word) DO UPDATE SET ways = excluded.ways",
                    word, JSON.stringify(keep));
    }
    return [200, keep.length ? "kept" : "removed"];
  }
}

// Plugin download counts. POST {id, ip} counts one; GET answers {id: n}.
// POST /uploads {ip, add} counts an address's submissions this hour (in an
// object of its own, "submissions").
export class Counts {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.sql = ctx.storage.sql;
    this.sql.exec("CREATE TABLE IF NOT EXISTS n (id TEXT PRIMARY KEY, c INTEGER NOT NULL)");
    this.sql.exec("CREATE TABLE IF NOT EXISTS seen (k TEXT PRIMARY KEY, day INTEGER NOT NULL)");
    dayTables(this.sql);
  }

  async alarm() { dayForget(this.sql); }

  // A row an upload; `day` holds the hour here.
  async uploads({ ip, add }) {
    const who = await dayWho(this.ctx, ip);
    const hour = Math.floor(Date.now() / 3600000);
    this.sql.exec("DELETE FROM seen WHERE day < ?", hour);
    if (add) this.sql.exec("INSERT INTO seen (k, day) VALUES (?, ?)", `${who}|${crypto.randomUUID()}`, hour);
    const n = this.sql.exec("SELECT COUNT(*) AS n FROM seen WHERE k LIKE ?", who + "|%").toArray()[0].n;
    return Response.json({ n });
  }

  async fetch(req) {
    if (req.method !== "POST") {
      const out = {};
      for (const r of this.sql.exec("SELECT id, c FROM n")) out[r.id] = r.c;
      return Response.json(out);
    }
    if (new URL(req.url).pathname === "/uploads") return this.uploads(await req.json());
    const { id, ip } = await req.json();
    if (!/^[a-z0-9][a-z0-9_-]{0,47}$/.test(id || "")) return new Response("bad id", { status: 400 });
    const day = Math.floor(Date.now() / 86400000);
    const who = await dayWho(this.ctx, ip);
    const k = `${who}|${id}`;
    if (this.sql.exec("SELECT 1 FROM seen WHERE k = ?", k).toArray().length === 0) {
      this.sql.exec("INSERT INTO seen (k, day) VALUES (?, ?)", k, day);
      this.sql.exec("INSERT INTO n (id, c) VALUES (?, 1) "
                    + "ON CONFLICT(id) DO UPDATE SET c = c + 1", id);
    }
    return new Response("counted");
  }
}
