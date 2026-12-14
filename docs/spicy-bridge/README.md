# Spicy Lyrics SDK page (test only)

The page `mild-lyrics/spicy_bridge.py` opens in the system webview when
Settings → Sources → **Spicy Lyrics via** is set to **SDK (system webview)**.
That route is for testing. The main route is **API key**, `/v1` with the
shipped key, and it stays the default.

After Spicy Lyrics' move to approved apps, a Website or Library app's client key
(`sl_pk_…`) works only through Spicy's client SDK, which runs only on a web
page. This is that page:

- it loads the SDK from `https://cdn.spicylyrics.org/sdk.js`;
- it answers the calls the helper makes;
- it shows Turnstile's box when the check wants a click.

## Which key

An app has one type, so it holds one kind of key. The shipped key
(`SPICY_SHIPPED_KEY`) belongs to an app approved as a **Server** app. The SDK
refuses it with `wrong_app_type` ("this app calls the API directly"); this was
checked on 2026-12-11. So the SDK route never uses it:

- It takes a Website app's client key from `SPICY_LYRICS_SDK_KEY`, or from
  `SPICY_SDK_SHIPPED_KEY` in `lyric_sources.py` (empty for now).
- Without one, it stops at once with `sdk_key_missing`. No helper starts and
  nothing is sent.
- A secret `sl_sk_` key is never handed to the page.

## Before it can work

1. A **Website** app at Spicy Lyrics, separate from the Server app, with its
   own client key.
2. This folder deployed to an https address of your own. For example, on
   Cloudflare Pages:

       npx wrangler pages deploy docs/spicy-bridge --project-name mild-spicy-bridge

3. That exact origin added to the Website app's list of sites.
4. The address in `SPICY_BRIDGE_URL`, the key in `SPICY_LYRICS_SDK_KEY`.
   Leave `BRIDGE_URL` in `spicy_bridge.py` empty while the page is a test page.
5. The webview, installed only on request:

       python mild-setup.py --add spicy-sdk:pywebview,spicy-sdk:pythonnet   (Windows)
       python mild-setup.py --add spicy-sdk:pywebview,spicy-sdk:PyGObject   (Linux, after WebKitGTK)

Then choose **SDK (system webview)** in Settings → Sources. Nothing switches
by itself.

## What it costs (Windows, WebView2 158, measured 2026-12-11)

- **Memory:** about 150 MB private across 9 processes while the helper is
  up. 64 MB of that is the helper's own Python, because pywebview needs
  pythonnet and .NET on Windows. The rest is WebView2.
- **GPU:** 0 MB, hidden or shown, with the `--disable-gpu` flag it sets.
  Without the flag the shown window took 22.8 MB of shared GPU memory and
  202 MB private.
- **Lifetime:** it starts on the first SDK call and exits after 10 idle
  minutes, along with all its processes. `SPICY_BRIDGE_IDLE` shortens that for
  tests. It also exits when the window switches back to API key, or when the
  SDK refuses the app or key for the run (`wrong_app_type`, `not_approved`,
  `origin_not_allowed`, `key_refused`, …). After such a refusal it is not
  asked again that run.

## What the Terms ask of us here

- The page names the SDK and says what its frame receives. It says that this
  goes to Cloudflare Turnstile, and links Spicy's SDK Privacy Notice. The
  README says the same.
- The app is not directed at children, and no personal data is passed to the
  SDK.
- The check is never automated around. The helper stays hidden only while
  the check needs nothing, and shows itself as soon as it wants a click.

## Trying it locally

Serve the folder and point the helper at it:

    python -m http.server 8765 --bind 127.0.0.1 -d docs/spicy-bridge
    set SPICY_BRIDGE_URL=http://127.0.0.1:8765/
    set SPICY_LYRICS_SDK_KEY=sl_pk_...
    python mild-lyrics/spicy_bridge.py lyrics 4PTG3Z6ehGkBFwjybzWkR8

The page loading, the SDK answering and its error coming back as a `code` show
that the whole path works. With the Server app's key the answer is
`wrong_app_type`. With a Website app's key on an origin that isn't in its list,
the answer is `origin_not_allowed`.
