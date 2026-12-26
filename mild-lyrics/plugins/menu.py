"""Their settings in the menu."""

from __future__ import annotations

from . import hooks
from .hooks import _notes, _PLUGINS
from .installing import open_folder, pick_and_install
from .manifest import _spec, describe, HOME, HOST_KEYS, permissions, PREFIX, walls_said
from .process import Plugin


# -------------------------------------------------------------------- menu
def _section_name(p: Plugin, taken: set) -> str:
    name = p.name if p.name not in taken else f"{p.name} (plugin)"

    taken.add(name)
    return name


def menu_sections(taken: set) -> tuple[list, dict]:
    """(MENU_SECTIONS entries, DRAWER_ORDER entries): a Plugins tab with the
    folder and installer, then one tab per plugin -- its switch and then its
    settings in plugin.json's order, headings included."""
    sections = [("Plugins", [
        ("Browse plugins", "plugins_browse", "action", None),
        ("Plugins folder", "plugins_folder", "action", None),
        ("Install a plugin", "plugins_install", "action", None),
        ("Submit a plugin", "plugins_submit", "action", None),
    ])]
    order = {}

    _notes.clear()
    for p in _PLUGINS.values():
        name = _section_name(p, taken)

        if p.manifest.get("note"):
            _notes[name] = str(p.manifest["note"])

        rows = [(p.name, PREFIX + p.id, "bool", None)]
        keys = [PREFIX + p.id]

        if permissions(p.manifest)["home_servers"]:
            rows.append(("Home servers", f"{PREFIX}{p.id}.{HOME}", "bool", None))
            keys.append(f"{PREFIX}{p.id}.{HOME}")

        for s in p.manifest.get("settings") or []:
            if "heading" in s:
                keys.append(("h", str(s["heading"])))
                continue

            key = f"{PREFIX}{p.id}.{s['key']}"

            rows.append((str(s.get("label") or s["key"]), key, s["kind"],
                         _spec(s)))
            keys.append(key)

        sections.append((name, rows))

        order[name] = keys

    return sections, order


def note(section: str) -> str:
    """The line under a plugin's tab title, from its plugin.json."""
    return _notes.get(section, "")


def owns(key) -> bool:
    return isinstance(key, str) and (key.startswith(PREFIX) or key in HOST_KEYS)


def _split(key: str) -> tuple[Plugin | None, str | None]:
    rest = key[len(PREFIX):]
    pid, _, sub = rest.partition(".")

    return _PLUGINS.get(pid), (sub or None)


def text_keys() -> dict:
    """{menu key: hint} for every text and secret row, for the text box."""
    out = {}

    for p in _PLUGINS.values():
        for k, s in p.settings.items():
            if s["kind"] in ("text", "secret"):
                out[f"{PREFIX}{p.id}.{k}"] = str(
                    s.get("hint") or f"{p.name}: {s.get('label') or k}")

    return out


def value(key: str):
    if key in HOST_KEYS:
        return None

    p, sub = _split(key)

    if p is None:
        return None

    if sub is None:
        return p.values["on"] and not p.error

    if sub == HOME:
        return p.home_on()

    s = p.settings.get(sub)

    return None if s is None or s["kind"] == "action" else p.values.get(sub)


def change(key: str, value) -> None:
    p, sub = _split(key)

    if p is None:
        return

    if sub is None:
        on = bool(value)
        p.values["on"] = on

        p.save()
        if on and (p.stale or p.removed):
            if hooks._toast:
                hooks._toast(f"{p.name} was {'removed' if p.removed else 'updated'}"
                       " · restart Mild Lyrics")
        elif on and not p.allowed():
            p.values["on"] = False

            p.save()

            def ok(_d=None):
                p.grant()
                change(key, True)

            from plugins import plugin_store as ST

            ST.ask({"title": f"Let {p.name} run?",
                    "body": [f"{p.name} {p.version} asks to:"]
                    + [f"• {line}" for line in describe(p.manifest)] + [walls_said()],
                    "yes": "Allow", "default_no": True, "ok": ok})
        elif on:
            p.error = ""

            p.start()
            if p.error and hooks._toast:
                hooks._toast(f"{p.name} failed: {p.error}")
        else:
            p.error = ""

            p.stop()

        return

    if sub == HOME:
        if permissions(p.manifest)["home_servers"]:
            p.values[HOME] = bool(value)        # the proxy and audio_answer ask at each use

            p.save()

        return

    if sub in p.settings:
        p.put(sub, value)


def said(key: str) -> str | None:
    """What the Plugins rows and a plugin's switch read beside their labels;
    None for a plugin's own settings, which read as any row of their kind."""
    if key == "plugins_folder":
        n = len(_PLUGINS)

        return f"{n} installed" if n else "none installed"

    if key == "plugins_install":
        return "folder or .zip"

    if key == "plugins_browse":
        from plugins import plugin_store

        return plugin_store.said()

    if key == "plugins_submit":
        return "for the marketplace"

    p, sub = _split(key)

    if p is None:
        return ""

    return p.said() if sub is None else None


def verb(key: str) -> str:
    if key == "plugins_folder":
        return "Open"

    if key == "plugins_install":
        return "Install…"

    if key == "plugins_browse":
        return "Browse…"

    if key == "plugins_submit":
        return "Submit…"

    p, sub = _split(key)
    s = p.settings.get(sub) if p is not None and sub else None

    return str((s or {}).get("verb") or "Run")


def run(key: str) -> None:
    """An action row was pressed."""
    if key == "plugins_folder":
        open_folder()
        return

    if key == "plugins_install":
        pick_and_install()
        return

    if key == "plugins_browse":
        from plugins import plugin_store

        plugin_store.browse()
        return

    if key == "plugins_submit":
        from plugins import plugin_store

        plugin_store.pick_and_submit()
        return

    p, sub = _split(key)

    if p is None or sub is None:
        return

    if not p.running:
        if hooks._toast:
            hooks._toast(f"{p.name}: switch it on first")

        return

    p.send(t="action", key=sub)
