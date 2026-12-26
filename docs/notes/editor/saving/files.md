# editor/saving/files.py

## 2026-12-24

A lyric, an export, the settings and the backups' index were written over the old
file in place: a full disk or a crash halfway left half a file and nothing of the
old one. `write_whole` writes beside it and renames. Where the folder refuses a new
file but the old file can be written, it falls back to writing in place. A link is
followed, so the file it names is what changes, and its mode is kept.
