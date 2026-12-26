# Third-party notices

Mild Lyrics is licensed under the GNU Affero General Public License, version 3
or (at your option) any later version, except for the code ported from AMLL,
which is version 3 only (see `LICENSE` and the README). Parts of it are ports
of other people's code, listed here with their licenses. Libraries that are
installed separately and only imported (PyQt6, pykakasi, torch and the rest of
what `mild-setup.py` installs) are not copied into this repository and keep
their own licenses.


## Ported code

### applemusic-like-lyrics (AMLL)

<https://github.com/amll-dev/applemusic-like-lyrics>
Copyright (C) Steve-xmh and the AMLL contributors.
Licensed under the GNU Affero General Public License, version 3 only.

In `mild-lyrics/renderers/amll.py` and `easing.py`, the per-letter emphasis and float of the `amll`
renderer (from `packages/core/src/lyric-player/dom/animation/{emphasize,float}/index.ts`)
and the solved spring `Spring` (from `packages/core/src/utils/spring.ts`,
`packages/core/src/lyric-player/base/spring.ts` and `derivative.ts`).

### spicetify-visualizer (NCS Visualizer)

<https://github.com/Konsl/spicetify-visualizer>
Copyright (c) Konsl and the spicetify-visualizer contributors.
Licensed under the MIT License (see the repository's `LICENSE`).

In `mild-lyrics/drawing/ncs_viz.py`, the `ncs` visualiser: the dot sheet displaced by
fractal noise and held in a feathered sphere sized by loudness, its constants,
and the glow taken as the max of the blurred and sharp dots (from
`src/components/renderer/NCSVisualizer.tsx` and
`src/shaders/ncs-visualizer/{particle,dot,blur,finalize}.ts`), redrawn with
numpy rather than WebGL.

### Spicy Lyrics

<https://github.com/Spikerko/spicy-lyrics>
Copyright (C) Spikerko and the Spicy Lyrics contributors.
Licensed under the GNU Affero General Public License, version 3.

In `mild-lyrics/renderers/spicy.py` and `spicy_curves.py`, the `Spicy` renderer: a port of
`src/utils/Lyrics/Animator/Lyrics/LyricsAnimator.ts`, its DOM applyer,
`Emphasize.ts`, `IsLetterCapable.ts`, `Shared.ts`, `ScrollToActiveLine.ts`,
`LyricsVirtualizer.ts` and the CSS in `src/css/Lyrics/Mixed.css`.

The port is unofficial: Mild Lyrics is not made or endorsed by Spicy
Lyrics. Its lyrics come from the Spicy Lyrics API, under the API's own
terms (<https://developers.spicylyrics.org/terms>), which this license
does not cover.

### spr

<https://github.com/Fraktality/spr>
Copyright (c) 2023 Fractality.
Licensed under the MIT License (text below).

In `mild-lyrics/renderers/spicy_curves.py`, the stepped spring `_Spr`, as Spicy Lyrics
ships it.

### QQMusicDES

<https://github.com/wangqr/QQMusicDES>
Copyright (c) 2019 wangqr.
Licensed under the MIT License (text below).

In `mild-lyrics/sources/qrc.py`, the DES that decrypts QQ Music's QRC
files.

### Kawarp

<https://github.com/better-lyrics/kawarp>
Copyright (c) 2026 Better Lyrics.
Licensed under the MIT License (text below).

In `mild-lyrics/drawing/kawarp.py`, the Kawarp background: its tint, Kawase blur,
simplex domain warp and output shaders from `packages/core/src/index.ts`,
ported from WebGL to numpy.

### crypto-algorithms

<https://github.com/B-Con/crypto-algorithms>
By Brad Conte, released into the public domain.

The textbook DES that QQMusicDES is built on. No license applies; credited
at the author's request.


### SongRec

<https://github.com/marin-m/SongRec>
By marin-m and contributors. Licensed under the GNU General Public License,
version 3.

In `mild-lyrics/music/recognise.py`, the Shazam signature (`peaks`, `pack`):
written in numpy after SongRec's implementation of the format. The request
that carries it is shaped as the one shazamio
(<https://github.com/shazamio/ShazamIO>, MIT) makes.


### Bibby

<https://github.com/runner-66/bibby>
Copyright (c) 2026 runner-66.
Licensed under the MIT License (`mild-lyrics/bibby/LICENSE.txt`).

In `mild-lyrics/bibby/`, the time-stretch and pitch engine: the libraries of
release v0.2.1 for Linux, macOS and Windows, unchanged but for their names,
called from `mild-lyrics/sound/bibby.py`.

### UVR MDX-Net vocal model

<https://github.com/TRvlvr/model_repo>

Sing (`mild-lyrics/sound/sing.py`) separates vocals with `UVR_MDXNET_9482.onnx`
from the Ultimate Vocal Remover project's public model release. The model is
not part of this repository or its releases: it is downloaded from that
release the first time Sing is used, and checked against a fixed SHA-256. It
runs through onnxruntime (MIT), an optional dependency. The spectrogram
framing around it follows Ultimate Vocal Remover's MDX code (MIT).

### Lucide

<https://lucide.dev>
Copyright (c) for portions of Lucide are held by Cole Bemis 2013-2022 as part
of Feather (MIT). All other copyright (c) for Lucide are held by Lucide
Contributors 2022. Licensed under the ISC License (text below).

In `mild-lyrics/drawing/home_icons.py`, the icon outlines the home page draws.


## Data

### MIT KEMAR HRTF measurements

<https://sound.media.mit.edu/resources/KEMAR.html>
Copyright 1994 MIT Media Laboratory. Bill Gardner and Keith Martin, "HRTF
Measurements of a KEMAR Dummy-Head Microphone", MIT Media Lab Perceptual
Computing Technical Report #280, 1994. Provided free with no restrictions on
use, provided the authors are cited.

`mild-lyrics/hrtf/kemar-crossfeed-48k.wav` is derived from two of its "normal
pinna" head-related impulse responses (azimuth 30 degrees at 0 elevation, near
and far ear): the far ear's response relative to the near one's (interaural
delay and head shadow), at half strength, equalized and resampled to 48 kHz, for
the "spatial" headphone sound in `mild-lyrics/gapless_player/effects.py`.

### The CMU Pronouncing Dictionary

<https://github.com/cmusphinx/cmudict>
Copyright (C) 1993-2015 Carnegie Mellon University. All rights reserved.
Licensed under the BSD License (below).

In `editor/splits/split_model.json`, the words under `counted`: how many syllables the
dictionary gives them decided how the editor splits them.


## MIT License

Applies to spr, QQMusicDES and Kawarp, each under its own copyright line above.

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.


## BSD License

Applies to the CMU Pronouncing Dictionary.

    Redistribution and use in source and binary forms, with or without
    modification, are permitted provided that the following conditions
    are met:

    1. Redistributions of source code must retain the above copyright
       notice, this list of conditions and the following disclaimer.
       The contents of this file are deemed to be source code.

    2. Redistributions in binary form must reproduce the above copyright
       notice, this list of conditions and the following disclaimer in
       the documentation and/or other materials provided with the
       distribution.

    This work was supported in part by funding from the Defense Advanced
    Research Projects Agency, the Office of Naval Research and the National
    Science Foundation of the United States of America, and by member
    companies of the Carnegie Mellon Sphinx Speech Consortium. We acknowledge
    the contributions of many volunteers to the expansion and improvement of
    this dictionary.

    THIS SOFTWARE IS PROVIDED BY CARNEGIE MELLON UNIVERSITY ``AS IS'' AND
    ANY EXPRESSED OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO,
    THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR
    PURPOSE ARE DISCLAIMED.  IN NO EVENT SHALL CARNEGIE MELLON UNIVERSITY
    NOR ITS EMPLOYEES BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
    SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
    LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
    DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
    THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
    (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
    OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.


## ISC License

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY
SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION
OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF OR IN
CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.
