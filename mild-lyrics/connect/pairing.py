"""The key, turning it on and off, and devices still on another key."""

from __future__ import annotations

import secrets
import time

from PyQt6.QtCore import QTimer

from online import listen_along as LN
from .cloud import Cloud
from .lan import _own_addresses, Lan
from .wire import (
    code_of, HAND_KEY_AGAIN, HAND_KEY_WAIT, KIND, link_of, note, OTHER_FOR, PORT, read_code,
    unseal,
)


class Pairing:
    """The key, turning it on and off, and devices still on another key."""

    # ------------------------------------------------------------ the key
    @property
    def key(self) -> bytes:
        return self.store.key

    def paired(self) -> bool:
        return bool(self.store.key)

    def code(self) -> str:
        return code_of(self.store.key) if self.store.key else ""

    def link(self) -> str:
        return link_of(self.store.key) if self.store.key else ""

    def new_key(self) -> str:
        """A fresh key: the devices that had the old one are left behind (they keep it, unheard)."""
        self.stop()

        self.store.key, self.store.known, self.store.old = secrets.token_bytes(32), {}, []
        self.store.on = True

        self.store.save()
        self.start()
        return self.code()

    def use_code(self, text: str) -> bool:
        """Join the devices that hold this key. The devices paired here so far are told to come along
        ("key", sealed with the old key), so pairing a new device joins everyone into one group
        instead of trading one for the other."""
        k = read_code(text)

        if k is None:
            return False

        moving = bool(self.store.key) and k != self.store.key

        self.stop(move_to=k if moving else None)
        if moving:
            self.store.keep_old(self.store.key, k)

        self.store.key, self.store.on = k, True

        self.store.save()
        self.start()
        return True

    def _move_to(self, d: str, z) -> None:
        """The others moved to a new key: follow them (after this message is done with)."""
        try:
            k = bytes.fromhex(str(z))
        except ValueError:
            return

        if len(k) != 32 or k == self.store.key:
            return

        note("connect-moved", by=d, name=self.name_of(d))

        def go():
            self.stop(keep_on=True)
            self.store.keep_old(self.store.key, k)

            self.store.key, self.store.on = k, True

            self.store.save()
            self.start()

        QTimer.singleShot(0, go)

    def forget_device(self, d: str) -> None:
        """Drop a paired device that is not seen right now (a phone reinstalled under a new
        id leaves its old one behind). One still around comes back when it is next heard."""
        if d == self.store.me or (self.devices.get(d) or {}).get("via"):
            return

        self.store.known.pop(d, None)
        self.devices.pop(d, None)
        self.store.save()
        self.changed.emit()

    def forget(self) -> None:
        self.stop()

        if self._files is not None:         # the devices let go of may not fetch our files any more
            self._files.close()

            self._files = None

        self.store.key, self.store.on, self.store.known, self.store.old = b"", False, {}, []

        self.store.save()
        self.changed.emit()

    # ------------------------------------------------------------ on and off
    def on(self) -> bool:
        return self.lan is not None

    def start(self) -> bool:
        if self.on() or not self.store.key:
            return self.on()

        self.store.on = True

        self.store.save()

        self.lan = Lan(self.store.key, self.store.me, self.store.name, "pc", self.port, self.hints, self)

        self.lan.got.connect(lambda d, m: self._got(d, m, "lan"))
        self.lan.peers_changed.connect(self._peers_changed)
        self.lan.other.connect(self._other_beacon)
        self._cloud_up()

        self._tick.start()
        note("connect-on", me=self.store.me, lan=self.lan.udp_ok)
        self.changed.emit()
        return True

    def _cloud_up(self) -> None:
        """The way over the internet: when it is on, and our own server may be used."""
        if not self.store.cloud or LN.MISSING or not getattr(self.v, "our_server", True):
            return

        try:
            self.cloud = Cloud(self.store.key, self.store.me, self.base, self)

            self.cloud.got.connect(lambda d, m: self._got(d, m, "cloud"))
            self.cloud.peers_changed.connect(self._peers_changed)
            self.cloud.link.ready.connect(lambda _o: QTimer.singleShot(300, self._hello_cloud))
        except Exception as e:                       # noqa: BLE001
            note("connect-cloud-error", why=str(e))

            self.cloud = None

    def server_moved(self) -> None:
        """Our own server may be used from now, or not any more; the local network stays as it is."""
        if not self.on():
            return

        if self.cloud is None:
            self._cloud_up()
        elif not getattr(self.v, "our_server", True):
            self.cloud.close()
            self.cloud.deleteLater()

            self.cloud = None

        self.changed.emit()

    def stop(self, keep_on: bool = False, move_to: bytes | None = None) -> None:
        """Disconnect; the key stays, so Connect again joins the same devices. [move_to]: a new key the
        devices paired so far are told to follow."""
        if move_to and (self.lan is not None or self.cloud is not None):
            self._broadcast({"t": "key", "z": move_to.hex()})

        if self.lan is not None or self.cloud is not None:
            self._broadcast({"t": "bye"})

        self._tick.stop()
        for t in (self.lan, self.cloud):
            if t is not None:
                t.close()
                t.deleteLater()

        self.lan = self.cloud = None

        self._leave_remote()
        self.devices.clear()

        self.active = "" if self.active != self.store.me else self.active

        if not keep_on:
            self.store.on = False

            self.store.save()

        self.changed.emit()

    def set_cloud(self, on: bool) -> None:
        self.store.cloud = bool(on)

        self.store.save()
        if self.on():
            self.stop(keep_on=True)
            self.start()

    def rename(self, name: str) -> None:
        self.store.name = (name.strip() or self.store.name)[:40]

        self.store.save()
        if self.on():
            self.stop(keep_on=True)
            self.start()

    def said(self) -> str:
        if not self.store.key:
            return "not paired"

        if not self.on():
            return "disconnected"

        n = len([d for d in self.devices.values() if d.get("via")])

        if n:
            who = self.name_of(self.active) if self.active and self.active != self.store.me else ""

            return f"{n} device{'s' if n != 1 else ''}" + (f" · playing on {who}" if who else "")

        if self.cloud is not None and self.cloud.why:
            return f"looking on this network · {self.cloud.why}"

        return "looking for your devices…"

    # ------------------------------------------------------------ devices on another key
    def other_codes(self) -> list[str]:
        """Addresses on this network beaconing Mild Connect under a code that is not this device's
        and none it held before (a device paired elsewhere since), seen in the last OTHER_FOR s.
        To count or compare, never to show."""
        now = time.monotonic()

        return sorted(h for h, t in self._others.items() if now - t < OTHER_FOR)

    def _other_beacon(self, data: bytes, host: str, port: int) -> None:
        """A beacon under another key. Under one this device held before, from a device paired here:
        it was away when the group moved, so it is handed the key now. Under any other: other_codes()."""
        tag = data[4:12]

        for k in self.store.old:
            if LN._derive(k, b"lan", 8, KIND) != tag:
                continue

            m = unseal(k, data[12:])
            d = str((m or {}).get("d") or "")[:16]

            if d and d != self.store.me and d in self.store.known:
                self._hand_key(k, d, host, port)

            return

        if self.hints or host not in _own_addresses():        # tests run every device on this machine
            now = time.monotonic()
            self._others = {h: t for h, t in self._others.items() if now - t < OTHER_FOR}
            fresh = host not in self._others
            self._others[host] = now

            if fresh:
                self.changed.emit()

    def _hand_key(self, old: bytes, d: str, host: str, port: int) -> None:
        """Bring `d` along to this device's key: a link of its own under the old key, beaconing only at
        `host`, which hands over the key (sealed with the old one, as "key" always is) and closes. The
        other side does what it does for any "key", so a device on an older build follows too."""
        now = time.monotonic()

        if now - self._handed_key.get(d, -1e9) < HAND_KEY_AGAIN or not self.store.key:
            return

        self._handed_key[d] = now
        key = self.store.key
        link = Lan(old, self.store.me, self.store.name, "pc", 0, [(host, port or PORT)], self, wide=False)

        self._hand_links.append(link)
        note("connect-hand-key", to=d)

        state = {"sent": False}

        def close():
            if link in self._hand_links:
                self._hand_links.remove(link)
                link.close()
                link.deleteLater()

        def up():
            if not state["sent"] and d in link.linked():
                state["sent"] = link.send(d, {"t": "key", "z": key.hex()})

                QTimer.singleShot(1500, close)

        link.peers_changed.connect(up)
        QTimer.singleShot(int(HAND_KEY_WAIT * 1000), lambda: None if state["sent"] else close())

    def name_of(self, d: str) -> str:
        if d == self.store.me:
            return self.store.name

        return (self.devices.get(d) or self.store.known.get(d) or {}).get("name") or "another device"

    def device_list(self) -> list[dict]:
        """For the menu: this one first, then the others seen, with whether each plays."""
        out = [{"d": self.store.me, "name": self.store.name, "kind": "pc", "here": True,
                "on": True, "active": self.active == self.store.me}]

        for d, info in sorted(self.store.known.items(), key=lambda kv: kv[1].get("name", "")):
            live = self.devices.get(d) or {}

            out.append({"d": d, "name": live.get("name") or info.get("name") or "a device",
                        "kind": live.get("kind") or info.get("kind") or "", "here": False,
                        "on": bool(live.get("via")), "active": self.active == d})

        return out
