# The recap (`play_log.recap`, `home_pages.page_recap`)

## 2026-11-15 — a recap of a month or a year

Your stats has a fourth tab, Recap. Week, Month and Year are rolling windows;
a recap is a calendar period: this month, the three before it, and each year
the log reaches (`play_log.spans`). Periods from before the log began are not
offered.

`play_log.recap(rows, start, end)` gives the card its figures: time listened,
plays, songs, artists, days; the top five artists and songs; the biggest
day; the longest run of days in a row with a play; the hour most of it fell
in; artists never played before the period (three named, the rest counted);
the first song played through; the most skipped song, when skipped three
times or more; lyric lines followed. A play counts as it does everywhere
else (`PlayLog.counted`); an artist is a row's first-named one.

Save image draws the same card (`paint_recap`) into a picture at twice the
size, on the page's base colour, and hands it to `LyricsView.save_picture`:
the save folder and the clipboard, as the lyric card goes.

Everything is from `plays.jsonl` on this computer. Nothing is fetched and
nothing is sent.

Tested on a made-up log (counts, streak, new artists, the empty log and an
empty period) and in an offscreen snapshot of the page.
