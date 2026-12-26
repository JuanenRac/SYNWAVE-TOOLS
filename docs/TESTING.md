# Testing SYNWAVE-TOOLS

```bash
./build-test.sh      # Linux, macOS
build-test.bat       # Windows
```

| Files | What they cover |
|---|---|
| `test_manifests*.py` | scan of the repository manifests, also damaged ones |
| `test_frequency_plan.py` | arithmetic of a frequency plan, with invented converter figures |
| `test_eti.py`, `test_edi.py` | analyzers, with the invented multiplexes of `dab_samples.py`, also damaged and random input |
| `test_decoder.py` | DAB+ reader: Reed-Solomon, damaged super frames, labels, DL Plus and slideshow, built by `dabplus_samples.py`; random input |
| `test_audio.py` | DAB sound against a plain coder in `mp2_samples.py`, label and slideshow in layer II frames, LOAS framing, the external AAC command |
| `test_native_receiver.py` | `synwave-rx`, built by the test (Linux with a C compiler): same Layer II samples as the Python decoder, DAB+, Reed-Solomon, label, DL Plus tags, slideshow, EDI and PFT (also over UDP and with lost fragments), damaged input, and the web player decoding with it (file, live ETI and live EDI with lost fragments) |
| `test_formats_compare.py` | the frames of the comparison with other programs are lined up by their count |
| `test_receiver.py` | software receiver: list, choice, sound, level meter, missing frames, EDI, standard output (no AAC decoder: a stand-in) |
| `test_player.py` | the page of the player: list, sound as WAV, what is refused, password, which decoder |
| `test_fast_paths.py` | the shorter ways of the analyzers and the receiver against the long ones |
| `test_convert.py` | stream converter: every format and back, PFT with lost fragments, cuts, rhythm, UDP, TCP, WebSocket, EDI finder |
| `test_records.py` | check of record files |
| `test_inspector.py` | every FIG the inspector decodes (`fig_samples.py`), cut and random input, containers, FIC dump, EDI over TCP |

The workflow `Reference compare` gives ETI files of `synwave-muxd`, of `odr-dabmux` (the package of the distribution, on the runner only) and of
`fig_samples.py` to the inspector and to etisnoop, and fails when a value both read differs (`tools/inspect_compare.py`), also for every character of
the EBU Latin table used in labels and for the streamed and framed forms of ETI.

The workflow `MUX output` also reads the output of `synwave-muxd` of SYNWAVE-MUX with the analyzers.

The workflow `Chain` builds `synwave-encoderd` of SYNWAVE-ENCODER and `synwave-muxd`, feeds the first into the second and compares, byte by byte,
the sub-channel read back from the ETI and EDI files with what the encoder wrote, then the label, the tags and the picture read by the DAB+ reader
with what was given to the encoder (`tools/chain_check.py`). The DAB+ audio of that part is silence. It also puts test access units in DAB+ super frames and test Layer II frames (made by `synwave-dabframes`) through the multiplexer, compares both sub-channels byte by byte, and checks that five wrong bytes in every Reed-Solomon word are corrected and six are reported. Last, `synwave-dabframes` takes the label from the metadata of what is playing and a picture from a folder, puts them in DAB+ super frames (of silence and of test access units) and the reader must give both back.

Its last steps (`tools/audio_check.py`) make Layer II streams with `twolame`, put the PAD of the encoder in one of them, send it through the
multiplexer and compare the sound read from ETI and EDI with what `ffmpeg` decodes (at most two steps of 16 bits apart); the silent DAB+ units go
to `ffmpeg` through `--aac-command`. Both programs are installed on the runner only.

The workflow `Receiver` puts AAC LC (`synwave-encoderd`), layer II (`twolame`), HE-AAC and HE-AAC v2 (ODR-AudioEnc) services in one ensemble and
compares what the software receiver gives with what dablin decodes from the same super frame (difference under -60 dB, after the first
0.1 s), the label and picture, the list, EDI from a file and
over UDP, and standard input to standard output (`tools/receiver_check.py`). Those programs are installed or built on the runner only.

The same workflow then receives that ensemble from end to end with no radio (`tools/sdr_check.py`): `synwave-dabmod` of SYNWAVE-RF makes its I/Q, a
**simulated** tuner gives it out at the pace of a receiver with noise (20 dB) and a frequency error (12.3 kHz), `synwave-iq2eti` of
SYNWAVE-RF-ANALYZER demodulates it as it comes, and `synwave-rx` and the web player receive it live; the sound of AAC LC and layer II is that of the
ETI itself (difference under -40 dB). It also measures the processor time and memory of the player with each decoder (`tools/player_speed.py`, on
x86-64 and ARM64), and builds, installs and uses the Debian package of the native receiver on both.

The workflow `Convert` lets `odr-dabmux` write one ensemble as raw, streamed and framed ETI and as EDI with PFT over UDP, and checks that the
converter reads all four, writes their containers, restores their EDI with fragments lost, and records and plays it back at 24 ms per frame; dablin
and `odr-dabmod` read the EDI it writes (`tools/convert_check.py`). Those programs are installed on the runner only.

No tool talks to hardware.
