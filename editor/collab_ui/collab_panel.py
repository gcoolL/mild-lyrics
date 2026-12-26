"""Multiplayer's panel beside the lyric -- hosting and joining, then People,
Chat and Notes -- and its strip in the status row. What they do is the
Controller's (collab_ui.py); notes in docs/notes/editor/collab_ui/collab_panel.md."""

from __future__ import annotations

import html
import re

from PyQt6.QtCore import QPoint, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QScrollArea, QSizePolicy, QSpinBox, QStackedWidget,
    QTextBrowser, QVBoxLayout, QWidget,
)

from .. import collab as C, keys as K
from ..widgets import glass as G, theme as T
from ..widgets.server_first import server_first

WIDTH = 340
# A link as people paste one: http(s)://… or www.…, up to whitespace.
LINK = re.compile(r"\b(?:https?://|www\.)[^\s<>\"‹›]+", re.IGNORECASE)
# Qt's own link colour is pure blue, which all but vanishes on the dark
# glass both looks use.
LINK_INK = "#8ab4ff"


def linkify(text: str) -> str:
    """Plain text as HTML, every link in it clickable. Each link SHOWS its
    own address -- nobody in a session can make one read as something else
    -- and only http(s) is ever a link. Trailing punctuation is the
    sentence's ("see https://x.org/a."), and a closing bracket is the
    link's only when the link opened one (Wikipedia's "…_(band)")."""
    out, at = [], 0

    for m in LINK.finditer(text):
        url = m.group(0)

        while url and (url[-1] in ".,;:!?'\"]}" or (
                url[-1] == ")" and url.count("(") < url.count(")"))):
            url = url[:-1]

        if len(url) < 8:
            continue

        href = url if url.lower().startswith(("http://", "https://")) \
            else "https://" + url

        out.append(html.escape(text[at:m.start()]))
        out.append(f'<a href="{html.escape(href, quote=True)}" '
                   f'style="color:{LINK_INK}">{html.escape(url)}</a>')

        at = m.start() + len(url)

    out.append(html.escape(text[at:]))
    return "".join(out)


def _plain(label: QLabel) -> QLabel:
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _text(text: str = "", hint: bool = False, wrap: bool = True) -> QLabel:
    lab = _plain(QLabel(text))

    lab.setWordWrap(wrap)
    if hint:
        lab.setProperty("hint", "1")

    return lab


def _button(label: str, fn, tip: str = "", prop: str = "") -> QPushButton:
    b = QPushButton(label)

    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if tip:
        b.setToolTip(tip)

    if prop:
        b.setProperty(prop, "1")

    b.clicked.connect(lambda _c=False: fn())
    return b


def _clear(lay) -> None:
    while lay.count():
        it = lay.takeAt(0)

        if it.widget() is not None:
            it.widget().hide()
            it.widget().deleteLater()
        elif it.layout() is not None:
            _clear(it.layout())


class _Elided(QLabel):
    """One line of plain text that gives way instead of widening its row;
    `tail` is said after it and never cut."""

    def __init__(self, text: str, tail: str = "") -> None:
        super().__init__(text)

        self.tail = tail

        _plain(self)
        self.setSizePolicy(QSizePolicy.Policy.Ignored,
                           QSizePolicy.Policy.Preferred)
        self.setToolTip("")

    def paintEvent(self, _ev) -> None:                    # noqa: N802 (Qt name)
        from PyQt6.QtGui import QPainter

        p = QPainter(self)

        p.setPen(self.palette().color(self.foregroundRole()))
        p.setFont(self.font())

        fm = self.fontMetrics()

        p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignVCenter
                                    | Qt.AlignmentFlag.AlignLeft),
                   fm.elidedText(
                       self.text(), Qt.TextElideMode.ElideRight,
                       self.width() - fm.horizontalAdvance(self.tail))
                   + self.tail)


# --------------------------------------------------------- the status row
class Strip(QWidget):
    """Who is here, in their colours, in the status row, and what needs an
    answer. A name is a button: it goes to where that person is."""

    picked = pyqtSignal(int)

    def __init__(self) -> None:
        super().__init__()

        out = QHBoxLayout(self)

        out.setContentsMargins(0, 0, 0, 0)
        out.setSpacing(10)

        self.note = QHBoxLayout()

        self.note.setSpacing(6)
        out.addLayout(self.note)

        self.lay = QHBoxLayout()

        self.lay.setSpacing(10)
        out.addLayout(self.lay)

        self._shown: list = []
        self._noted: tuple = ("", ())
        self._acts: list = []

        self.hide()

    def show_people(self, people: list[tuple]) -> None:
        """[(pid, colour, name, where)] -- plain text, every one of them (a
        button's text is never read as markup)."""
        if people == self._shown:
            return

        self._shown = people

        _clear(self.lay)
        for pid, colour, name, where in people:
            name = name if len(name) <= 20 else name[:19] + "…"
            dot = _plain(QLabel("●"))

            dot.setStyleSheet(f"color:{colour};")
            self.lay.addWidget(dot)

            who = QPushButton(f"{name}{'  ' + where if where else ''}")

            who.setFlat(True)
            who.setCursor(Qt.CursorShape.PointingHandCursor)
            who.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            who.setToolTip("Go to where they are")
            who.setStyleSheet("QPushButton { color: rgba(234,234,234,170);"
                              " border: none; background: transparent;"
                              " padding: 0px; }"
                              " QPushButton:hover { color: white; }")
            who.clicked.connect(lambda _c=False, p=pid: self.picked.emit(p))
            self.lay.addWidget(who)

        self.setVisible(bool(people) or bool(self._noted[0]))

    def show_note(self, text: str, buttons: list) -> None:
        """A sentence and the buttons that answer it, (label, function); they
        take no focus, so the keys go on tapping."""
        self._acts = [fn for _label, fn in buttons]
        sig = (text, tuple(label for label, _fn in buttons))

        if sig == self._noted:
            return

        self._noted = sig

        _clear(self.note)
        if text:
            lab = _plain(QLabel(text))

            lab.setStyleSheet("color: rgb(255,205,120); font-weight: 600;")
            self.note.addWidget(lab)
            for i, (label, _fn) in enumerate(buttons):
                b = _button(label, lambda i=i: self._acts[i](), prop="ghost")

                b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                b.setStyleSheet("QPushButton { color: rgb(255,205,120);"
                                " border: 1px solid rgba(255,190,80,150);"
                                " border-radius: 6px; padding: 1px 9px;"
                                " min-height: 0px; }"
                                " QPushButton:hover { color: white; }")
                self.note.addWidget(b)

        self.setVisible(bool(self._shown) or bool(text))


# -------------------------------------------------------- the host leaving
def ask_leave(parent, able: list, others: list) -> tuple[str, int | None]:
    """The host is leaving a session with `others` (names) in it: ("hand",
    who) from `able` (pid, name), ("end", None) or ("stay", None)."""
    dlg = QDialog(parent)

    dlg.setWindowTitle("Leave the session?")

    box = QVBoxLayout(dlg)
    names = others[0] if len(others) == 1 else \
        ", ".join(others[:-1]) + f" and {others[-1]}"

    box.addWidget(_text(f"You are hosting for {names}. The session ends for "
                        "them too, unless somebody takes over."))

    got: list = ["stay", None]

    def pick(what: str) -> None:
        got[:] = [what, who.currentData() if what == "hand" else None]

        dlg.accept()

    who = QComboBox()

    for pid, name in able:
        who.addItem(name, pid)

    if able:
        row = QHBoxLayout()

        if len(able) == 1:
            who.hide()

            hand = _button(f"Hand over to {able[0][1]}", lambda: pick("hand"))
        else:
            hand = _button("Hand over to", lambda: pick("hand"))

        hand.setProperty("primary", "1")
        row.addWidget(hand)
        row.addWidget(who, 1)
        if len(able) == 1:
            row.addStretch(1)

        box.addLayout(row)

    row = QHBoxLayout()

    row.addWidget(_button("End it for everyone", lambda: pick("end")))

    stay = _button("Stay", dlg.reject)

    row.addWidget(stay)
    row.addStretch(1)
    box.addLayout(row)
    dlg.setMinimumWidth(T.px(420))
    dlg.exec()
    dlg.deleteLater()
    return got[0], got[1]


# --------------------------------------------------------------- the panel
class Panel(QFrame):
    """Start, connecting, or in a session: one page of `pages` for each. The
    controller tells it what changed; what it shows is asked for afresh."""

    START, JOINING, ROOM = 0, 1, 2
    TABS = ("People", "Chat", "Notes")

    def __init__(self, ctl) -> None:
        super().__init__()

        self.ctl = ctl
        self._where: dict = {}            # person -> the label saying where they are
        self._counted: dict = {}          # person -> (lines timed, lines claimed)
        self._sig = self._chat_sig = self._notes_sig = None     # what is drawn

        self.setObjectName("mp")

        self._copy_next = False
        self._seen_chat = self._seen_notes = 0
        self._notes_focus: int | None = None
        self.invite_code = self.reply_code = ""
        col = self.col = QVBoxLayout(self)
        head = QHBoxLayout()
        self.title = _plain(QLabel("Multiplayer"))

        head.addWidget(self.title, 1)

        self.leave_btn = _button("Leave", self._leave,
                                 "Leave the session. You keep the lyric.",
                                 "ghost")

        self.leave_btn.hide()
        head.addWidget(self.leave_btn)

        self.shut = _button("✕", self.close_up, "Close the panel. The session "
                            "goes on.", "ghost")

        head.addWidget(self.shut)
        col.addLayout(head)

        self.pages = QStackedWidget()

        self.pages.addWidget(self._start_page())
        self.pages.addWidget(self._joining_page())
        self.pages.addWidget(self._room_page())
        col.addWidget(self.pages, 1)

        self.status = _text("", hint=True)

        self.status.hide()
        col.addWidget(self.status)

        # Counting the timed lines walks them all: a moment after the tap.
        self.counts = QTimer(self)

        self.counts.setSingleShot(True)
        self.counts.setInterval(400)
        self.counts.timeout.connect(self._count)
        QGuiApplication.clipboard().dataChanged.connect(self._clipboard)
        self.hide()

    # -- looks
    def dress(self) -> None:
        """For the interface that is on, at today's text size."""
        new = T.LOOK == "new"

        self.setProperty("glass", "1" if new else "")
        self.setStyleSheet("" if new else
                           f"QFrame#mp {{ border: none; border-left: 1px solid"
                           f" {T.LINE}; }}")
        G.restyle(self)
        self.setFixedWidth(T.px(WIDTH if new else WIDTH - 20))

        m = T.px(14 if new else 10)

        self.col.setContentsMargins(m, T.px(10), m, m)
        self.col.setSpacing(T.px(10))
        self.title.setFont(T.font(17 if new else 14, 700))

        self._sig = None

        self.refresh_people()

    def open(self) -> None:
        self.show()

        self._sig = self._chat_sig = self._notes_sig = None

        self.refresh_people()
        self.show_notes(True)
        self.show_chat(stick=True)
        if self.pages.currentIndex() == self.START:
            self._clipboard()
            (self.invite_in if self.name.text().strip()
             else self.name).setFocus()

    def close_up(self) -> None:
        self.ctl.dock(False)
        self.ctl.ed.list.setFocus()

    def keyPressEvent(self, ev) -> None:                  # noqa: N802 (Qt name)
        """Esc goes back to the lyric, rather than letting its lines go."""
        if ev.key() == Qt.Key.Key_Escape:
            self.ctl.ed.list.setFocus()
            ev.accept()
            return

        super().keyPressEvent(ev)

    # ------------------------------------------------------------ starting
    def _start_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)

        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(T.px(10))
        lay.addWidget(_text("Edit a lyric together, each in your own editor.",
                            hint=True))
        lay.addWidget(_text("Your name"))

        self.name = QLineEdit(str(K.config().get("collab_name") or ""))

        self.name.setMaxLength(C.MAX_NAME)
        self.name.setPlaceholderText("what the others see")
        self.name.editingFinished.connect(self._renamed)
        lay.addWidget(self.name)

        self.host_btn = _button("Host a session", self._host, "Share the lyric "
                                "that is open. The invite is copied at once.")

        self.host_btn.setProperty("primary", "1")
        lay.addWidget(self.host_btn)
        lay.addSpacing(T.px(8))
        lay.addWidget(_text("Or join with an invite"))

        self.invite_in = QLineEdit()

        self.invite_in.setMaxLength(16384)
        self.invite_in.setPlaceholderText("paste it here")
        self.invite_in.textChanged.connect(self._invite_typed)
        self.invite_in.returnPressed.connect(self._join)
        lay.addWidget(self.invite_in)

        self.pass_in = QLineEdit(str(K.config().get("collab_lock_pass") or ""))

        self.pass_in.setPlaceholderText("its passphrase")
        if K.config().get("collab_lock_hide"):
            self.pass_in.setEchoMode(QLineEdit.EchoMode.Password)

        self.pass_in.returnPressed.connect(self._join)
        self.pass_in.hide()
        lay.addWidget(self.pass_in)

        self.join_btn = _button("Join", self._join, "The host's lyric opens in "
                                "place of yours, which is kept in Recover.")

        lay.addWidget(self.join_btn)
        lay.addStretch(1)
        lay.addWidget(_button(
            "Multiplayer settings…",
            lambda: self.ctl.ed.settings_dialogue("Multiplayer"),
            "Your own TURN server, and passphrases.", "ghost"),
            0, Qt.AlignmentFlag.AlignLeft)
        self._invite_typed("")
        return w

    def _named(self) -> bool:
        if C.clean_name(self.name.text()) == "someone":
            self.say("Type a name first — it is what the others see.")
            self.name.setFocus()
            return False

        self._renamed()
        return True

    def _renamed(self) -> None:
        name = self.name.text().strip()

        if name and name != str(K.config().get("collab_name") or ""):
            self.ctl.rename(name)

    def _relay_ok(self) -> bool:
        """Whether Mild Lyrics' server may carry the session, asked where it was not; a relay of their own may."""
        from .. import collab_net as NET

        return self.ctl._worker() != NET.WORKER or server_first(self)

    def _host(self) -> None:
        if not self._named():
            return

        if self.ctl.route() == "worker" and not self._relay_ok():
            return

        self.invite_code = ""
        self._copy_next = True
        why = self.ctl.host(self)

        self.say(why)
        if why:
            self._copy_next = False

        self.refresh_people()

    def _clipboard(self) -> None:
        """An invite on the clipboard is almost surely the one to join with."""
        if not self.isVisible() or self.pages.currentIndex() != self.START \
                or self.invite_in.text().strip():
            return

        from .. import collab_net as NET

        text = QGuiApplication.clipboard().text()[:NET.MAX_CODE + 64]

        if NET.is_invite(text) and "".join(text.split()) != self.invite_code:
            self.invite_in.setText("".join(text.split()))
            self.say("There is an invite on your clipboard — press Join.")

    def _invite_typed(self, text: str) -> None:
        self.join_btn.setEnabled(bool(text.strip()))
        self.join_btn.setProperty("primary", "1" if text.strip() else "")
        self.host_btn.setProperty("primary", "" if text.strip() else "1")
        G.restyle(self.join_btn)
        G.restyle(self.host_btn)
        self.pass_in.setVisible(self._locked(text))

    @staticmethod
    def _locked(code: str) -> bool:
        """Whether this invite asks for a passphrase."""
        from .. import collab_net as NET

        try:
            return NET._unpack("i", code).get("v") == NET.LOCKED
        except NET.BadCode:
            return False

    def _join(self) -> None:
        from .. import collab_net as NET

        code = self.invite_in.text()

        if not code.strip() or not self._named():
            return

        if NET.is_short(code) and not self._relay_ok():
            return

        self.reply_code = ""
        locked = self._locked(code)
        why = self.ctl.start_join(self, code,
                                  self.pass_in.text() if locked else "")

        self.say(why)
        if why.startswith(("this invite is locked", "that passphrase")):
            self.pass_in.setFocus()
            self.pass_in.selectAll()
        elif not why:
            self._to(self.JOINING)

    # ---------------------------------------------------------- connecting
    def _joining_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)

        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(T.px(10))

        self.joining = _text("Joining…")

        lay.addWidget(self.joining)

        # Only for a host on a TURN server of their own.
        self.reply_box = QWidget()
        rl = QVBoxLayout(self.reply_box)

        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(_text("Send this reply back to the host:"))

        self.reply = QPlainTextEdit()

        self.reply.setReadOnly(True)
        self.reply.setFixedHeight(T.px(84))
        rl.addWidget(self.reply)
        rl.addWidget(_button("Copy the reply", lambda: self._copy(
            self.reply_code, "reply copied")))
        self.reply_box.hide()
        lay.addWidget(self.reply_box)
        lay.addWidget(_button("Cancel", self._cancel_join))
        lay.addStretch(1)
        return w

    def _cancel_join(self) -> None:
        self.ctl.leave()
        self.say("")
        self._to(self.START)

    # -------------------------------------------------------- in a session
    def _room_page(self) -> QWidget:
        w = QWidget()
        lay = self.room = QVBoxLayout(w)

        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(T.px(10))

        self.bar = QFrame()

        self.bar.setObjectName("mpbar")
        self.bar.setStyleSheet(
            "QFrame#mpbar { background: rgba(255,190,80,30); border: 1px solid"
            " rgba(255,190,80,120); border-radius: 8px; }")

        self.bar_lay = QVBoxLayout(self.bar)

        lay.addWidget(self.bar)

        self.tabs = G.Segmented(self.TABS, self.TABS[0])

        self.tabs.picked.connect(self._tab)
        lay.addWidget(self.tabs, 0, Qt.AlignmentFlag.AlignLeft)

        self.views = QStackedWidget()

        lay.addWidget(self.views, 1)
        self.views.addWidget(self._people_view())
        self.views.addWidget(self._chat_view())
        self.views.addWidget(self._notes_view())
        return w

    def _tab(self, name: str) -> None:
        self.tabs.set_value(name)
        self.views.setCurrentIndex(self.TABS.index(name))
        if name == "Chat":
            self._chat_sig = None

            self.show_chat(stick=True)
            self.chat_in.setFocus()
        elif name == "Notes":
            self._notes_focus = None

            self.show_notes(True)

        self._unread()

    def _unread(self) -> None:
        """How much there is on a page that is not showing."""
        at = self.views.currentIndex() if self.isVisible() \
            and self.pages.currentIndex() == self.ROOM else -1
        chat = max((m["i"] for m in self.ctl.chat_log()), default=0)
        notes = sum(len(n) for n in self.ctl.notes().values())

        if at == 1:
            self._seen_chat = chat

        if at == 2:
            self._seen_notes = notes

        me = self.ctl.me()
        new = sum(m["i"] > self._seen_chat and m["by"] != me
                  for m in self.ctl.chat_log())
        self._seen_notes = min(self._seen_notes, notes)

        for name, n in (("Chat", new), ("Notes", notes - self._seen_notes)):
            self.tabs.buttons[name].setText(f"{name} {n}" if n else name)

    # -- people
    def _people_view(self) -> QWidget:
        w = QWidget()
        lay = self.people_col = QVBoxLayout(w)

        lay.setContentsMargins(0, 0, T.px(4), 0)
        lay.setSpacing(T.px(10))

        self.people = QVBoxLayout()

        self.people.setSpacing(T.px(8))
        lay.addLayout(self.people)
        lay.addWidget(self._invite_box())
        lay.addWidget(G.rule(False))

        self.mine_lbl = _text("Your lines")

        lay.addWidget(self.mine_lbl)

        row = QHBoxLayout()
        self.claim_btn = _button(
            "Claim", lambda: self.say(self.ctl.claim_selection()),
            "The selected lines stay yours after you move off them.")

        row.addWidget(self.claim_btn)

        self.part_btn = _button(
            "Claim part", lambda: self.say(self.ctl.claim_part()),
            "The grouped part the cursor is in, everywhere it is sung.")

        row.addWidget(self.part_btn)

        self.free_btn = _button("Let go", lambda: self.say(self.ctl.release()),
                                "Let go of everything you claimed.")

        row.addWidget(self.free_btn)
        row.addStretch(1)
        lay.addLayout(row)

        self.all_btn = _button("Edit everything", self._everything)

        lay.addWidget(self.all_btn)

        self.share_btn = _button(
            "Split the song between us", lambda: self.say(self.ctl.share_out()),
            "Give each person sections to time. Repeats go to the same "
            "person. Replaces current claims.")

        lay.addWidget(self.share_btn)

        self.words_sw = G.Switch("Share lines word by word")

        self.words_sw.setToolTip("A cursor holds only its word, so two people "
                                 "can edit one line at once.")
        self.words_sw.toggled.connect(self.ctl.set_hold)
        lay.addWidget(self.words_sw)
        lay.addWidget(G.rule(False))

        from . import collab_voice as CV

        lay.addWidget(CV.VoiceRow(self.ctl.voice))

        self.song_lbl = _text("", hint=True)

        lay.addWidget(self.song_lbl)

        self.song_btn = _button("Get the host's song again",
                                self.ctl.fetch_song_again, prop="ghost")

        lay.addWidget(self.song_btn, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addStretch(1)

        area = QScrollArea()

        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(G.scroll_past(w))
        return area

    def _invite_box(self) -> QWidget:
        """The host's: the invite, who it lets in, and stopping it."""
        w = self.inv_box = QWidget()
        lay = QVBoxLayout(w)

        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(T.px(8))
        lay.addWidget(G.rule(False))

        row = QHBoxLayout()
        self.invite = QLineEdit()

        self.invite.setReadOnly(True)
        self.invite.setPlaceholderText("making an invite…")
        row.addWidget(self.invite, 1)

        self.copy_btn = _button("Copy", lambda: self._copy(
            self.invite_code, "invite copied"))

        self.copy_btn.setProperty("primary", "1")
        row.addWidget(self.copy_btn)
        lay.addLayout(row)

        row = QHBoxLayout()

        row.addWidget(_text("Lets in", wrap=False))

        self.seats = QSpinBox()

        self.seats.setRange(1, C.MAX_PEERS)
        self.seats.setValue(self.ctl.seats())
        self.seats.setToolTip("Also for the invite you already sent.")
        self.seats.valueChanged.connect(self.ctl.set_seats)
        row.addWidget(self.seats)

        self.kind = QComboBox()

        self.kind.addItems(["to edit", "to watch"])
        self.kind.setToolTip("Also for the invite you already sent.")
        self.kind.currentIndexChanged.connect(
            lambda i: self.ctl.net and self.ctl.net.set_watch(i == 1))
        row.addWidget(self.kind)
        row.addStretch(1)
        lay.addLayout(row)

        row = QHBoxLayout()
        self.seats_lbl = _text("", hint=True)

        row.addWidget(self.seats_lbl, 1)

        self.stop_btn = _button("Stop inviting", self._stop_or_new,
                                prop="ghost")

        row.addWidget(self.stop_btn)
        lay.addLayout(row)

        self.nat_lbl = _text("", hint=True)

        self.nat_lbl.hide()
        lay.addWidget(self.nat_lbl)

        # Through one's own TURN server the other side answers with a code.
        self.reply_row = QWidget()
        row = QHBoxLayout(self.reply_row)

        row.setContentsMargins(0, 0, 0, 0)

        self.reply_in = QLineEdit()

        self.reply_in.setMaxLength(16384)
        self.reply_in.setPlaceholderText("paste the reply they send back")
        self.reply_in.returnPressed.connect(self._take_reply)
        row.addWidget(self.reply_in, 1)
        row.addWidget(_button("Connect", self._take_reply))
        self.reply_row.hide()
        lay.addWidget(self.reply_row)
        return w

    def _stop_or_new(self) -> None:
        net = self.ctl.net

        if net is None:
            return

        if net.invite_state()[2]:
            self._copy_next = True

            self.say(self.ctl.new_invite())
        else:
            self.ctl.stop_inviting()

    def _take_reply(self) -> None:
        from .. import collab_net as NET

        if self.ctl.net is None or not self.reply_in.text().strip():
            return

        try:
            name = self.ctl.net.take_reply(self.reply_in.text())
        except NET.BadCode as e:
            self.say(str(e))
            return

        self.reply_in.clear()
        self.say(f"reaching {name}… (up to twenty seconds)")

    def _everything(self) -> None:
        if self.ctl.solo() is not None:
            self.ctl.everything_done()
        else:
            self.say(self.ctl.edit_everything())

    def _leave(self) -> None:
        said = self.ctl.ask_leave()

        if said:
            self.say(said)

    def _person(self, pid: int, p: dict) -> QWidget:
        ctl, s = self.ctl, self.ctl.session
        me, host = pid == s.me, s.role == "host"
        row = QWidget()
        h = QHBoxLayout(row)

        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(T.px(8))

        dot = _plain(QLabel("●"))

        dot.setStyleSheet(f"color:{p['c']};")
        h.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)

        text = QVBoxLayout()

        text.setSpacing(0)

        name = _Elided(p["n"], (" (you)" if me else "")
                       + (" · host" if pid == 0 else ""))

        name.setFont(T.font(14.5 if T.LOOK == "new" else 13, 650))
        text.addWidget(name)

        where = _Elided("")

        where.setProperty("hint", "1")
        where.setToolTip("Their line, and how many of the lines they claimed "
                         "are timed.")
        text.addWidget(where)

        self._where[pid] = where

        h.addLayout(text, 1)
        if not me:
            on = pid == ctl.following
            fol = _button("Following" if on else "Follow",
                          lambda: ctl.follow(pid),
                          "Keep their line in view, and your song where theirs "
                          "is, until you move your cursor or the song.",
                          "ghost")

            if on:
                fol.setStyleSheet("font-weight: 700;")

            h.addWidget(fol)

        if host and not me or pid == s.me:
            more = _button("⋯", lambda: self._more(more, pid), prop="ghost")

            more.setFixedWidth(T.px(34))
            h.addWidget(more)

        return row

    def _more(self, button, pid: int) -> None:
        self.more_menu(button, pid).exec(
            button.mapToGlobal(QPoint(0, button.height() + T.px(4))))

    def more_menu(self, button, pid: int):
        """What the ⋯ beside a name holds."""
        ctl, s = self.ctl, self.ctl.session
        p = s.peers.get(pid, {})
        name, ro = p.get("n", ""), bool(p.get("ro"))

        if pid == s.me:
            return G.rich_menu(button, [
                {"label": "Change my name…", "fn": self._rename}], 220)

        items = [
            {"label": "Go to their line", "fn": lambda: ctl.go_to(pid)},
            {"label": "Give them the selected lines", "enabled": not ro,
             "fn": lambda: self.say(ctl.give_selection(pid))},
            ({"label": "Take the whole lyric back",
              "fn": ctl.everything_done} if ctl.solo() == pid else
             {"label": "Let them edit everything", "enabled": not ro,
              "tip": "Everyone else waits until they are done.",
              "fn": lambda: self.say(ctl.edit_everything(pid))}),
            {"label": "Can edit", "toggle": lambda: not s.peers.get(
                pid, {}).get("ro"),
             "fn": lambda: ctl.set_role(pid, not s.peers.get(
                 pid, {}).get("ro"))},
            None,
            {"label": "Make them the host", "enabled": not ro,
             "tip": "You leave, and the session carries on with them.",
             "fn": lambda: self.say(ctl.hand_over(pid))},
            {"label": f"Remove {name}", "danger": True,
             "fn": lambda: ctl.kick(pid)},
        ]

        return G.rich_menu(button, items, 280)

    def _rename(self) -> None:
        from PyQt6.QtWidgets import QInputDialog

        text, ok = QInputDialog.getText(self, "Your name", "What the others see:",
                                        text=self.ctl.name())

        if ok and text.strip():
            self.name.setText(self.ctl.rename(text))

    def _place(self, pid: int, p: dict) -> str:
        """"line 12 · 5 of 9 lines timed", as it fits under a name."""
        doc = self.ctl.ed.doc
        bits = []

        if p.get("ro"):
            bits.append("watching")
        elif self.ctl.solo() == pid:
            bits.append("editing everything")

        at = p.get("at")
        line = next((i for i, ln in enumerate(doc.lines) if ln.uid == at[0]),
                    None) if at else None

        if line is not None:
            bits.append(f"line {line + 1}")

        done, n = self._counted.get(pid, (0, 0))

        if n:
            bits.append(f"{done} of {n} timed")

        how = self.ctl.path_of(pid)

        return " · ".join(bits + ([how] if how else [])) or "looking on"

    def _count(self) -> None:
        """How many of everybody's claimed lines have all their times."""
        if not self.isVisible() or not self.ctl.active() \
                or self.pages.currentIndex() != self.ROOM:
            return

        claimed = self.ctl.claimed()
        got: dict = {}

        for ln in self.ctl.ed.doc.lines if claimed else ():
            pid = claimed.get(ln.uid)

            if pid is not None:
                done, n = got.get(pid, (0, 0))
                full = all(s.timed for g in ln.groups() for s in g.syls)
                got[pid] = (done + bool(full), n + 1)

        self._counted = got

        self._places()

    def _places(self) -> None:
        s = self.ctl.session

        for pid, lab in self._where.items():
            p = s.peers.get(pid) if s is not None else None

            if p is not None:
                said = self._place(pid, p)

                if lab.text() != said:
                    lab.setText(said)
                    lab.update()

    def refresh_people(self) -> None:
        """Whichever page fits, and who is on it."""
        ctl, s = self.ctl, self.ctl.session
        live = ctl.active()

        self.leave_btn.setVisible(live)
        self._to(self.ROOM if live else
                 self.JOINING if s is not None else self.START)
        if not live:
            self._sig = None
            self._seen_chat = self._seen_notes = 0

            self.reply_box.setVisible(bool(self.reply_code) and s is not None)
            if s is None:
                self.kind.blockSignals(True)
                self.kind.setCurrentIndex(0)
                self.kind.blockSignals(False)

            return

        host, solo = s.role == "host", ctl.solo()
        note = ctl.banner()
        sig = (host, s.me, ctl.following, solo, T.LOOK, T.SCALE, note[0],
               s.hold_words, tuple(sorted((k, p["n"], p["c"], bool(p.get("ro")))
                                          for k, p in s.peers.items())))

        if sig != self._sig:
            self._sig = sig

            self._banner(*note)
            _clear(self.people)

            self._where = {}

            for pid, p in sorted(s.peers.items(), key=lambda kv: kv[0]):
                self.people.addWidget(self._person(pid, p))

            watching = bool(s.peers.get(s.me, {}).get("ro"))

            self.inv_box.setVisible(host)
            for w in (self.share_btn, self.words_sw):
                w.setVisible(host)

            for w in (self.mine_lbl, self.claim_btn, self.part_btn,
                      self.free_btn):
                w.setVisible(not watching)

            self.all_btn.setVisible(not watching)

            mine = solo is not None and (solo == s.me or host)

            self.all_btn.setText(
                "Done editing everything" if solo == s.me else
                "Take the whole lyric back" if mine else
                "Edit everything" if host else "Ask to edit everything")
            self.all_btn.setToolTip(
                "" if mine else "For changes to the whole lyric, such as an "
                "offset. Everyone else waits, and gets their lines back after.")
            self.all_btn.setEnabled(solo is None or mine)
            self.words_sw.blockSignals(True)
            self.words_sw.setChecked(bool(s.hold_words))
            self.words_sw.blockSignals(False)
            self.show_seats()
            self.show_song()

        self._places()
        self._unread()
        if not self.counts.isActive():
            self.counts.start()

    def _banner(self, text: str, buttons: list) -> None:
        _clear(self.bar_lay)
        self.bar.setVisible(bool(text))
        if not text:
            return

        self.bar_lay.addWidget(_text(text))
        if buttons:
            row = QHBoxLayout()

            for i, (label, _fn) in enumerate(buttons):
                b = _button(label, lambda i=i: self._pressed(i))

                if not i:
                    b.setProperty("primary", "1")

                row.addWidget(b)

            row.addStretch(1)
            self.bar_lay.addLayout(row)

    def _pressed(self, i: int) -> None:
        """The banner's buttons as they are now, not as they were drawn."""
        buttons = self.ctl.banner()[1]

        if i < len(buttons):
            buttons[i][1]()

    # -- chat
    def _chat_view(self) -> QWidget:
        """Chat for everyone in the session, kept as long as it lasts."""
        w = QWidget()
        lay = QVBoxLayout(w)

        lay.setContentsMargins(0, 0, 0, 0)

        self.chat_view = QTextBrowser()

        self.chat_view.setOpenExternalLinks(True)
        lay.addWidget(self.chat_view, 1)

        row = QHBoxLayout()
        self.chat_in = QLineEdit()

        self.chat_in.setMaxLength(C.MAX_CHAT)
        self.chat_in.setPlaceholderText("say something to everyone")
        self.chat_in.returnPressed.connect(self._send_chat)
        row.addWidget(self.chat_in, 1)

        self.chat_send = _button("Send", self._send_chat)

        row.addWidget(self.chat_send)
        lay.addLayout(row)
        return w

    def reading_chat(self) -> bool:
        return (self.isVisible() and self.pages.currentIndex() == self.ROOM
                and self.views.currentIndex() == 1)

    def _send_chat(self) -> None:
        text = self.chat_in.text().strip()

        if not text:
            return

        why = self.ctl.send_chat(text)

        if why:
            self.say(why)
            return

        self.chat_in.clear()

        self._chat_sig = None

        self.show_chat(stick=True)

    def show_chat(self, stick: bool = False) -> None:
        """The chat, newest at the bottom. It follows new messages while it
        is scrolled to the bottom (and always after one's own), and stays
        put while somebody has scrolled up to read."""
        log_, why = self.ctl.chat_log(), self.ctl.can_chat()
        sig = (tuple(m["i"] for m in log_[-1:]), len(log_), why)

        if sig == self._chat_sig:
            return

        self._chat_sig = sig

        self.chat_in.setEnabled(not why)
        self.chat_send.setEnabled(not why)

        bar = self.chat_view.verticalScrollBar()
        follow = stick or bar.value() >= bar.maximum() - 4
        was = bar.value()
        me = self.ctl.me()
        rows = [f'<p style="margin:2px 0"><b style="color:{m["c"]}">'
                f'{html.escape("you" if m["by"] == me else m["n"])}</b>: '
                f'{linkify(m["x"])}</p>' for m in log_]

        if not rows:
            rows = ['<p style="color:gray">'
                    + html.escape(why if why and why != "not in a session"
                                  else "No messages yet.") + "</p>"]

        self.chat_view.setHtml("".join(rows))
        bar.setValue(bar.maximum() if follow else was)
        self._unread()

    # -- notes
    def _notes_view(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)

        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(_text("Notes on lines. Not saved in the file.",
                            hint=True))

        scroll = self.notes_scroll = QScrollArea()

        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        inner = QWidget()
        self.notes_lay = QVBoxLayout(inner)

        self.notes_lay.setContentsMargins(0, 0, T.px(4), 0)
        self.notes_lay.addStretch(1)
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)

        row = QHBoxLayout()
        self.note_in = QLineEdit()

        self.note_in.setMaxLength(C.MAX_NOTE)
        self.note_in.setPlaceholderText("a note on your line")
        self.note_in.returnPressed.connect(self._add_note)
        row.addWidget(self.note_in, 1)
        row.addWidget(_button("Add", self._add_note))
        lay.addLayout(row)
        return w

    def to_notes(self, line: int) -> None:
        """The notes, at one line's: what its pill in the lyric opens."""
        self.tabs.set_value("Notes")
        self.views.setCurrentIndex(2)

        self._notes_focus = line

        self.show_notes(True)
        self.note_in.setFocus()
        self._unread()

    def _add_note(self) -> None:
        text = self.note_in.text().strip()

        if not text:
            return

        line = self._notes_focus

        if line is None or not 0 <= line < len(self.ctl.ed.doc.lines):
            line = self.ctl.ed.list.cursor[0]

        why = self.ctl.add_note(line, text)

        self.say(why)
        if not why:
            self.note_in.clear()

        self.show_notes(True)

    def show_notes(self, force: bool = False) -> None:
        """The notes, a row each; those of the line whose pill was clicked
        in bold, and scrolled to."""
        if self.views.currentIndex() != 2 and not force:
            self._unread()
            return

        doc = self.ctl.ed.doc
        at = {ln.uid: i for i, ln in enumerate(doc.lines)}
        rows = sorted(((at[u], u, n) for u, ns in self.ctl.notes().items()
                       if u in at for n in ns), key=lambda r: (r[0], r[2]["i"]))
        focus = self._notes_focus
        sig = (focus, [(i, u, n["i"], n["x"], n["n"]) for i, u, n in rows])

        self.note_in.setPlaceholderText(
            f"a note on line {focus + 1}" if focus is not None
            else "a note on your line")
        if sig == self._notes_sig and not force:
            return

        self._notes_sig = sig

        while self.notes_lay.count() > 1:
            it = self.notes_lay.takeAt(0)

            if it.widget() is not None:
                it.widget().hide()
                it.widget().deleteLater()

        s = self.ctl.session
        me, host = self.ctl.me(), s is not None and s.role == "host"
        first = None

        for line, uid, n in rows:
            row = QWidget()
            col = QVBoxLayout(row)

            col.setContentsMargins(0, 0, 0, T.px(6))
            col.setSpacing(0)

            top = QHBoxLayout()
            go = _button(f"Line {line + 1}", lambda i=line: self.go_line(i),
                         "Go to it", "ghost")

            top.addWidget(go)

            by = _Elided(n["n"])

            by.setProperty("hint", "1")
            top.addWidget(by, 1)
            if host or n["by"] == me:
                top.addWidget(_button("Delete", lambda u=uid, i=n["i"]:
                                      self.ctl.remove_note(u, i),
                                      prop="ghost"))

            col.addLayout(top)

            lab = QLabel(linkify(n["x"]))

            lab.setTextFormat(Qt.TextFormat.RichText)
            lab.setOpenExternalLinks(True)
            lab.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextBrowserInteraction)
            lab.setWordWrap(True)
            if line == focus:
                lab.setStyleSheet("font-weight: 700;")

                first = first or row

            col.addWidget(lab)
            self.notes_lay.insertWidget(self.notes_lay.count() - 1, row)

        if not rows:
            self.notes_lay.insertWidget(0, _text("No notes yet."))

        if first is not None:
            # Once the rows are laid out, or there is nowhere yet to scroll to.
            QTimer.singleShot(0, lambda w=first:
                              self.notes_scroll.ensureWidgetVisible(w))

        self._unread()

    def go_line(self, line: int) -> None:
        L = self.ctl.ed.list
        r = L.row_for(line, 0)

        if r is not None:
            L.reveal_row(r)
            L.viewport().update()

    # -------------------------------------------------------------- told
    def _to(self, page: int) -> None:
        self.pages.setCurrentIndex(page)

    def _copy(self, text: str, said: str) -> None:
        if text:
            QGuiApplication.clipboard().setText(text)
            self.say(said)

    def say(self, text: str) -> None:
        self.status.setText(text or "")
        self.status.setVisible(bool(text))
        if self.pages.currentIndex() == self.JOINING:
            self.joining.setText(text or "Joining…")
            self.status.hide()

    def show_code(self, kind: str, code: str) -> None:
        if kind == "reply":
            self.reply_code = code

            self.reply.setPlainText(code)
            self.reply_box.show()
            return

        self.invite_code = code

        self.invite.setText(code)
        self.invite.setCursorPosition(0)
        if self._copy_next:
            self._copy_next = False

            self._copy(code, "Invite copied — send it to whoever is joining.")

        self.show_seats()

    def show_seats(self) -> None:
        net, s = self.ctl.net, self.ctl.session

        if net is None or s is None or s.role != "host":
            return

        joined, seats, shut = net.invite_state()
        stopped = bool(shut) and joined < seats

        self.seats_lbl.setText(
            "Nobody else can join." if stopped else
            f"All {seats} have joined." if shut and seats > 1 else
            "They have joined." if shut else
            f"{joined} of {seats} joined." if joined else
            "Nobody has joined yet.")
        self.stop_btn.setText("New invite" if shut else "Stop inviting")
        self.stop_btn.setToolTip(
            "" if shut else "Nobody else gets in with an invite you sent. "
            "Whoever is here stays.")
        for w in (self.invite, self.copy_btn, self.seats, self.kind):
            w.setEnabled(not stopped)

        if self.seats.value() != net.seats:
            self.seats.blockSignals(True)
            self.seats.setValue(net.seats)
            self.seats.blockSignals(False)

    def show_nat(self, v: dict) -> None:
        """How others get in, where there is anything to say: only through a
        TURN server of one's own."""
        host = bool(self.ctl.session and self.ctl.session.role == "host")
        net = self.ctl.net

        self.reply_row.setVisible(host and not v.get("worker"))

        text = ""

        if v.get("worker"):
            pass
        elif v.get("relay_only"):
            text = (f"⚠ The TURN server did not start: {v.get('relay_why')}."
                    if not v.get("relay") else
                    "Through your TURN server. "
                    + ("Locked with your passphrase: send that separately."
                       if host and net is not None and net.locked() else
                       "Anyone with the invite can join." if host else ""))
        elif not host:
            sealed = bool(net is not None and net.peer_invite
                          and net.peer_invite.get("box"))
            text = ("The reply shares your IP address with the host."
                    + ("" if sealed else " Their editor is outdated: send it "
                       "to them privately."))

        self.nat_lbl.setText(text if host else "")
        self.nat_lbl.setVisible(bool(text) and host)
        if text and not host:
            self.joining.setText(text)

    def show_song(self) -> None:
        info = self.ctl.host_song
        joined = self.ctl.joined()

        self.song_btn.setVisible(joined and bool(info))
        if not joined:
            self.song_lbl.setText("The others get the same song as you.")
        elif not info:
            self.song_lbl.setText("The host has not opened a song yet.")
        else:
            state = self.ctl.song_state or "here"

            self.song_lbl.setText(
                f"Song: {info['title'] or '?'}"
                + (f" — {info['artist']}" if info["artist"] else "")
                + ("" if state == "here" else f" ({state})"))

    def failed(self, why: str) -> None:
        """Not in: back to the first page, with the reason."""
        self._to(self.START)
        self.say(f"Could not connect: {why}.")

    def joined(self) -> None:
        self.invite_in.clear()
        self.say("")
        self.refresh_people()
        self.show_song()
