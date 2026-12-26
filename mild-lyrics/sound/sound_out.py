"""The format an output is opened in. A Bluetooth headset whose microphone is in use (a call) goes
into its call mode: one channel. Qt refuses a stereo stream there ("QAudioFormat not supported by
QAudioDevice"), so nothing played for as long as the call lasted (2026-12-17). Such an output gets
the two channels as one. Notes: docs/notes/mild-lyrics/gapless_player.md."""

from __future__ import annotations


def fresh(dev):
    """`dev` as it is now: a QAudioDevice keeps the channels it had when it was asked for, and Qt
    calls it equal to the same headset in its other mode."""
    from PyQt6.QtMultimedia import QMediaDevices

    for d in QMediaDevices.audioOutputs():
        if d.id() == dev.id():
            return d

    return dev


def float_format(dev, rate: int):
    """Float32 at `rate` for `dev`: stereo, or mono where only that is taken."""
    from PyQt6.QtMultimedia import QAudioFormat

    C = QAudioFormat.ChannelConfig

    def made(channels: int, config):
        fmt = QAudioFormat()

        fmt.setSampleRate(rate)
        fmt.setChannelCount(channels)
        # Named: without it the stream is aux0,aux1, which the volume bar leaves to voice chat.
        fmt.setChannelConfig(config)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Float)
        return fmt

    stereo = made(2, C.ChannelConfigStereo)

    if not dev.isFormatSupported(stereo):
        mono = made(1, C.ChannelConfigMono)

        if dev.isFormatSupported(mono):
            return mono

    return stereo


def packed(x, channels: int) -> bytes:
    """Stereo float32 frames [n, 2] as the output takes them."""
    return (x if channels == 2 else x.mean(axis=1, dtype=x.dtype)).tobytes()
