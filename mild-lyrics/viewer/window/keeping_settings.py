"""Settings gathered and written, and the window closed."""

from __future__ import annotations

from PyQt6.QtCore import QEvent
from PyQt6.QtGui import QColor

import lyric_sources as LS
import plugins as PL
import supervise as SV
from drawing import perf_opts as POPT
from online import discord_presence as DP, lastfm as FM
from popups import upnext_pop as UN
from system import chores as CH
from viewer import home_settings as HOME
from ..config import app_dir, CONFIG, save_settings
from ..defaults import BATTERY_KEYS, BLEND_KEY, SRC_ATTR, SYNC_DEFAULT


class KeepingSettings:
    """Settings gathered and written, and the window closed."""

    def settings_dict(self) -> dict:
        return {
                "offset": round(self.offset, 3),
                "offsets_device": self.device_offsets(),
                "preset": self.preset,
                "presets": {n: dict(v) for n, v in self.presets.items()},
                "font_scale": round(self.font_scale, 2),
                "blur": self.blur_scale,
                "glow": self.glow_scale,
                "word_glow": self.word_glow,
                "pop_glow": self.pop_glow,
                "glow_tint": self.glow_tint,
                "panel": self.show_panel,
                "art_side": self.art_side,
                "view_mode": self.view_mode,
                "np_layout": self.np_layout,
                "transport": self.transport,
                "keymap": dict(self.keymap),
                "volume_bar": bool(self.show_volume),
                "listen_badge": bool(self.listen_badge),
                "voice_volume": round(self.voice_volume, 2),
                "voice_name": self.voice_name,
                "voice_denoise": bool(self.voice_denoise),
                "voice_sense": self.voice_sense,
                "settings_button": bool(self.show_gear),
                "status_pills": bool(self.status_pills),
                "show_quality": bool(self.show_quality),
                "middle_scroll": bool(self.middle_scroll),
                "nav_side": self.nav_side,
                "duet_colour": self.duet_colour,
                "font": self.font_name,
                "font_where": self.font_where,
                "src_order": ",".join(self.src_order),
                "sync_order": ",".join(self.sync_custom),
                "sync_off": ",".join(sorted(self.sync_off)),
                "sync_known": ",".join(SYNC_DEFAULT),
                "source_list": self.source_list,
                "motion_art": bool(self.motion_art),
                "art_halo": bool(self.art_halo),
                "art_viz": self.art_viz,
                "true_black": bool(self.true_black),
                "vignette": bool(self.vignette),
                "music_video": bool(self.music_video),
                "mv_players": self.mv_players,
                "viz_on_video": bool(self.viz_on_video),
                "mv_speed": round(float(self.mv_speed), 1),
                "mv_cuts": self.mv_cuts,
                "mv_sharpness": self.mv_sharpness,
                "bg": self.bg_mode,
                "backdrop": self.backdrop,
                "bg_fade": float(self.bg_fade),
                "mesh_style": self.mesh_style,
                "mesh_tint": round(self.mesh_tint, 2),
                "mesh_spread": round(self.mesh_spread, 2),
                "mesh_colours": int(self.mesh_colours),
                "kawarp_warp": round(self.kawarp_warp, 2),
                "kawarp_blur": int(self.kawarp_blur),
                "kawarp_saturation": round(self.kawarp_saturation, 2),
                "kawarp_scale": round(self.kawarp_scale, 2),
                "viz": round(self.viz, 2),
                "viz_mode": self.viz_mode,
                "viz_dim": round(self.viz_dim, 2),
                "bg_dim": round(self.bg_dim, 2),
                "bg_motion": round(self.bg_motion, 2),
                "align": self.align,
                "pop": self.pop,
                "rise": round(self.rise, 2),
                "line_drop": round(self.line_drop, 2),
                "renderer": (self._before_editor[3] if self._before_editor
                             else self._rev_home_renderer or self.renderer),
                "edge": self.edge,
                "focus": self.focus,
                "line_spacing": round(self.line_spacing, 2),
                "sung_colour": ("auto" if self._sung is None else
                               "white" if self._sung == QColor("white")
                               else self._sung.name()),
                "interlude": round(self.interlude, 2),
                "merge_ms": round(self.merge_ms, 1),
                "scroll_lead": round(self.scroll_lead, 2),
                "scroll_when": self.scroll_when,
                "focus_height": round(self.focus_height, 2),
                "hide_gaps": bool(self.hide_gaps),
                "resume_button": bool(self.resume_button),
                "resync": bool(self.resync),
                "auto_time": bool(self.auto_time),
                "any_player": bool(self.any_player),
                "open_spotify": bool(self.open_spotify),
                "yt_subs": bool(self.yt_subs),
                "tray": self.tray,
                "tray_told": bool(self.tray_told),
                "sends_told": self.sends_told,
                "sends_agreed": ",".join(sorted(self.sends_agreed)),
                "instances": self.instances,
                "port_hint": bool(self.port_hint),
                "update_check": bool(self.update_check),
                "auto_update": bool(self.auto_update),
                "show_changelog": bool(self.show_changelog),
                "last_version": self.last_version,
                "deps_offered": sorted(self.features.offered),
                "resync_reset": bool(self.resync_reset),
                "song_max": round(self.song_max, 1),
                "unpause_delay": round(self.clock.unpause_delay, 3),
                "unpause_mode": self.unpause_mode,
                "out_delay": self.out_delay,
                "instant_pause": self.instant_pause,
                "pop_min": round(self.pop_min, 2),
                "pop_linger": round(self.pop_linger, 2),
                "beat": round(self.beat_scale, 2),
                "roman": self.roman,
                "genius_auto": bool(self.genius_auto),
                "furigana": bool(self.furigana),
                **{attr: bool(getattr(self, attr))
                   for attr in SRC_ATTR.values()},
                **{attr: bool(getattr(self, attr))
                   for attr in BLEND_KEY.values()},
                **{attr: bool(getattr(self, attr))
                   for attr in LS.BASE_KEY.values()},
                "spotify_lookup": bool(self.spotify_lookup),
                "file_first": bool(self.file_first),
                "fold_adlibs": bool(self.fold_adlibs),
                "credits_top": bool(self.credits_top),
                "credits_pin": bool(self.credits_pin),
                "adlibs_with_line": bool(self.adlibs_with_line),
                "lone_adlibs": bool(self.lone_adlibs),
                "lone_adlibs_set": True,
                "adlibs_reorder": bool(self.adlibs_reorder),
                "review_adlibs_written": bool(self.review_adlibs_written),
                "credit_faces_on": bool(self.credit_faces_on),
                "review_marks": bool(self._before_editor[0]
                                     if self._before_editor
                                     else self.review_marks),
                "review_renderer": self.review_renderer,
                "review_on_editor": bool(self.review_on_editor),
                "review_on_ttml": bool(self.review_on_ttml),
                "review_auto_as": self.review_auto_as,
                "people_skip": list(self.people_skip),
                "people_pick": list(self.people_pick),
                "uncensor": bool(self.uncensor),
                "recognise": bool(self.recognise),
                "fetch_ahead": int(self.fetch_ahead),
                "spin": round(self.spin, 2),
                "zero_g": round(self.zero_g, 2),
                "clouds": round(self.clouds, 2),
                "float_up": round(self.float_up, 2),
                "off_by_one": round(self.off_by_one, 2),
                "searching": round(self.searching, 2),
                "peppers": round(self.peppers, 2),
                "jelly": round(self.jelly, 2),
                "periodic": self.periodic,
                "browse_now": bool(self.show_now_card),
                "browse_art": bool(self.browse_art),
                "fps_cap": round(self.fps_cap, 2),
                "fps_cap_set": True,
                "gpu": self.gpu,
                "power_save": self.power_save,
                "battery_fps": self.battery_fps,
                **{k: getattr(self, k) for k in BATTERY_KEYS[2:]},
                "reduce_motion": self.reduce_motion,
                "frame_ahead": self.frame_ahead,
                "vblank": self.vblank,
                "memory": self.memory,
                "save_fetched_dir": self.save_fetched_dir,
                "debug": self.debug,
                **{k: getattr(self, k) for k in DP.DEFAULTS},
                **{k: getattr(self, k) for k in HOME.DEFAULTS},
                **{k: getattr(self, k) for k in POPT.DEFAULTS},
                **{k: getattr(self, k) for k in FM.DEFAULTS},
                **{k: getattr(self, k) for k in UN.DEFAULTS},
        }

    def autosave(self, later: bool = False) -> None:
        """Write settings as soon as they change, by polling. `later`: off this thread; without,
        they are on disk when this returns. The songs' caches are replaced song by song, never
        changed in place, so only their outer dicts are copied: 7600 copies every 2 s kept
        setting off garbage collections."""
        if self.args.no_persist:
            return

        state = (self.settings_dict(), dict(self.offsets),
                 {t: dict(v) for t, v in self.romaji_fix.items()}, self.genius_token,
                 dict(self.genius_fix), dict(self.genius_rev), dict(self.est_raw))

        if state != self._saved or not CONFIG.exists():
            self._saved = state

            self._save_asked += 1
        elif later or self._save_done >= self._save_asked:
            return

        n = self._save_asked

        if later:
            CH.soon(lambda: self._save(n, state))
        else:
            self._save(n, state)

    def _save(self, n: int, state: tuple) -> None:
        """Settings number `n` written, unless they or newer ones are."""
        with self._save_lock:
            if self._save_done >= n:
                return

            if save_settings(*state):
                self._save_done = n
            else:
                self._saved = None          # tried again at the next look

    def changeEvent(self, ev) -> None:
        super().changeEvent(ev)
        if ev.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            self.tray_icon.minimised(ev.oldState())

    def closeEvent(self, ev) -> None:
        if self.tray_icon.takes_close(ev):
            ev.ignore()
            if self.listen.role == "hear":
                self.listen.stop(quiet=True)    # closed is left, even into the tray

            return

        self.taker.quit()                        # a take being sung is saved, on its own thread
        SV.down()                                # quitting: a crash from here on is not restarted
        if getattr(self, "local_player", None) is not None:
            self.local_player.hush()

        if getattr(self, "radio", None) is not None:
            self.radio.stop()

        self.tray_icon.close()
        if self.strip is not None:
            self.strip.apply(False, self.home_strip_size, self.home_strip_at)

        self.remote.stop()
        self.connect.stop(keep_on=True)          # the others hear "bye"; it reconnects at the next start
        self.overlay_page.stop()
        self.stop_pitch()
        self.stop_video()
        if self.line_feed is not None:
            self.line_feed.close()

        if getattr(self, "local_player", None) is not None:
            self.local_player.cast_stop(quiet=True)        # the device is told to stop

        hp = getattr(self, "_home", None)

        if hp is not None and getattr(hp, "fx", None) is not None:
            hp.fx.quit()                    # the system-wide sink gone, the old default output back

        self.unfollow_editor(pause=False)
        self.frame_timer.stop()
        self.poll_timer.stop()
        self.pump.stop()
        LS.offload.shutdown()

        self.fetcher.stop = True

        self.live_audio.stop()

        self.art_cache.stop = True
        self.motion.stop = True

        for _ in range(2):
            self.art_cache.q.put(None)

        self.motion.q.put(None)
        for sig in (self.fetcher.ready, self.fetcher.beat_ready,
                    self.fetcher.index_ready, self.fetcher.index_progress,
                    self.fetcher.genius_ready, self.fetcher.artists_ready,
                    self.fetcher.recents_ready, self.fetcher.catsearch_ready,
                    self.fetcher.gsearch_ready, self.fetcher.gmatch_ready,
                    self.fetcher.backfill_ready, self.fetcher.backfill_progress,
                    self.fetcher.queue_ready, self.fetcher.suggest_ready,
                    self.fetcher.discover_ready, self.fetcher.ne_roman_ready,
                    self.fetcher.apple_ready,
                    self.fetcher.album_ready, self.fetcher.id_played,
                    self.art_cache.loaded, self.motion.ready):
            try:
                sig.disconnect()
            except Exception:
                pass

        self.fetch_thread.join(timeout=0.6)
        self.discord_timer.stop()

        self.covers.stop = True

        self.presence.stop()
        if self.args.no_persist:
            self.listen.stop(quiet=True)
        else:
            self.listen.suspend(app_dir("config") / "listen-resume.json")

        self.plugin_timer.stop()
        PL.stop_all()
        if self._home is not None:
            self._home.close()

        if not self.args.no_persist and getattr(self, "local_player", None) is not None:
            self.local_player.save(self.player_state_path())

        if getattr(self, "mpris", None) is not None:
            self.mpris.close()

        self.autosave()
        if self.index.dirty:
            self.index.save()

        ev.accept()
