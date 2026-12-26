# Commands

All run from a checkout with `PYTHONPATH=src`. None of them talks to hardware.

## Frequency plan

```bash
python -m synwave_tools.frequency_plan profile.json [--variants variants.json] [--json]
```

```json
{"variant": "DEMO-LO", "carriers": [{"mode": "FM", "frequency_mhz": 98.0}]}
```

The converter figures of each variant are not kept in this repository. They are read from a private file given with `--variants` or in the
`SYNWAVE_FREQUENCY_PLAN` environment variable; without it there is no plan. The format, with invented values:

```json
{"useful_share": 0.5, "variants": {
  "DEMO-LO": {"dac_mhz": 1000, "rate_msps": 100, "lo_mhz": 294, "both_bands": false},
  "DEMO-DIRECT": {"dac_mhz": 5000, "rate_msps": 400, "lo_mhz": null, "centre_mhz": 150, "both_bands": true}}}
```

It gives, for each carrier, the baseband and offset figures and the DAC replica (with an analogue oscillator also the modulator image), and names the
products that fall on a carrier, in the other band or in the aeronautical band. `BLOCK` (exit code 1) refuses the plan: outside the band, carriers on
top of each other, FM and DAB together with a variant that cannot, or more bandwidth than the variant passes. `WARNING` names a product to measure. It
is arithmetic, so no plan is reported as validated.

## ETI analyzer

```bash
python -m synwave_tools.eti stream.eti [--json] [--strict] [--extract 5 subchannel.bin]
```

Reads ETI(NI) frames of 6144 bytes, one after another (`-` reads standard input). It checks the synchronisation word, the header and data CRCs, the
lengths, the padding, the frame count, the frame phase and the time stamps, decodes the FIC and compares it with the frames: start address, size and
protection of each sub-channel (equal error protection; the unequal error protection table is not checked), overlaps, capacity, services and labels.
Exit code 0 without errors, 1 with errors (`--strict`: or warnings), 2 when the file cannot be read. In a stream shorter than about two seconds,
FIG information not seen yet is only a note.

## EDI analyzer

```bash
python -m synwave_tools.edi stream.edi [--json] [--strict] [--extract 5 subchannel.bin]
python -m synwave_tools.edi --listen 127.0.0.1:12000 --datagrams 500 [--timeout 5]
```

A file holds AF packets and PFT fragments one after another. It does the same FIC and sub-channel checks as the ETI analyzer and counts lost,
repeated and late AF packets and PFT packets. Fragments lost in transport are restored with the Reed-Solomon parity when there is enough of it (a
warning). Wrong bytes at unknown places are reported, not corrected. Only the DETI protocol; TCF files and capture files are not read.

Both analyzers were written from the ETSI specifications (ETS 300 799, EN 300 401, TS 102 821, TS 102 693). They have only met streams made by
SYNWAVE and by their own tests: they are not a conformance certificate, and they say nothing about radio signals or hardware.

## Stream inspector

```bash
python -m synwave_tools.inspector stream.eti [--json] [--strict] [--extract 5 subchannel.bin]
python -m synwave_tools.inspector stream.edi --figs --fig 0/13
python -m synwave_tools.inspector stream.eti --carousel --frames 50
python -m synwave_tools.inspector --listen 127.0.0.1:12000 --datagrams 500     # EDI over UDP
python -m synwave_tools.inspector --connect 127.0.0.1:12000 --bytes 1000000   # EDI over TCP
```

It does the checks of the two analyzers and adds everything the FIC carries. It takes ETI(NI) as frames of 6144 bytes or with a length before each
frame ("streamed", "framed"), EDI as AF packets and PFT fragments, and with `--fic` a file of FIBs alone. The kind is taken from the first bytes.

The report (text, or JSON with `--json`) has the ensemble, every service with its labels (FIG 1 and the extended labels of FIG 2), programme type,
announcements and components, the sub-channels with their protection (equal and unequal), the time stamps with their UTC time, how often each FIG
comes and its longest gap, every different piece of signalling, the TAG items of EDI and the errors.

| Option | Effect |
|---|---|
| `--figs`, `--fig 0/1` | lists every FIG, decoded, with its frame, FIB and bytes (only those types with `--fig`) |
| `--carousel` | which FIGs each FIB of each frame carried |
| `--frames N` | stops after N frames |
| `--ignore-errors` | also reads frames with a wrong synchronisation word or header CRC and FIBs with a wrong CRC |

Decoded: FIG 0/0 to 0/3, 0/5 to 0/10, 0/13, 0/14, 0/17 to 0/19, 0/21, 0/24 to 0/26, FIG 1 and FIG 2. Any other FIG (for example transmitter
identification 0/11, emergency warning 0/15, FIG types 5 and 6) is counted and shown as bytes. It does not decode audio or measure audio levels
(see the audio reader) and does not decode the MNSC.

The workflow `Reference compare` runs it and [etisnoop](https://github.com/Opendigitalradio/etisnoop) on the same files and compares the values both
name, FIG by FIG. etisnoop is built on the runner from its own repository; nothing of it is part of this one.

## Player

```bash
python -m synwave_tools.player stream.eti                                   # then open http://127.0.0.1:8081/
python -m synwave_tools.player udp://127.0.0.1:12000 --web 127.0.0.1:9000   # EDI arriving over UDP
some-demodulator | python -m synwave_tools.player -                          # live, from standard input
```

A simple graphical player: a page in eight languages with the services of the stream, a play button, the dynamic label, the slideshow picture and the
level. It is a command of its own and nothing else starts it. The browser plays the sound (an endless WAV), so no sound library is needed; a stream is
decoded only while somebody listens. When the computer has `synwave-rx` (below; in the `PATH` or named in `SYNWAVE_RX`) it does the decoding, else
Python does; `--decoder native` or `--decoder python` chooses, and an empty `SYNWAVE_RX` hides the native receiver. A file is played from its start at its own speed, up to four listeners at once; a network input and standard input have one listener. Standard
input is read live: with `synwave-iq2eti` of SYNWAVE-RF-ANALYZER (`synwave-iq2eti - -`) in front, I/Q samples that arrive through a pipe, from a
recording or a simulated tuner, are heard in the page.
DAB+ needs libfaad2 on the computer that runs the player. It listens on 127.0.0.1 unless another address is written, and `--password-file FILE` asks
for a password (not encryption). It receives no radio.

## Native receiver

`synwave-rx` (`src/native`, C) does the everyday part of the software receiver with little processor time and memory: ETI(NI) and EDI from a file, a
pipe or UDP, one programme to WAV or raw samples, its dynamic label with its DL Plus tags, its slideshow and a level meter. It is a separate program beside the receiver written in
Python, and nothing starts it by itself. It builds with GCC or Clang; DAB+ needs libfaad2 on the computer that runs it (not to build it).

```bash
cmake -S src/native -B build/native -DCMAKE_BUILD_TYPE=Release && cmake --build build/native
build/native/synwave-rx stream.eti --list
build/native/synwave-rx stream.eti --service "Radio One" --wav out.wav --out received --meter
some-demodulator | build/native/synwave-rx - --first --pcm - | some-player        # live
build/native/synwave-rx stream.eti --first --wav - --realtime | some-player       # a file at its own speed
build/native/synwave-rx udp://:12000 --first --pcm - | some-player                 # EDI from the network
```

An EDI input of `udp://[HOST]:PORT` takes one AF packet or PFT fragment a datagram; without a host only this computer is listened on, a multicast
address is joined, and `--timeout SECONDS` (10) of silence ends it (0: never). It is not available on Windows. PFT fragments that are lost are restored
with the Reed-Solomon code when the sender added it; a packet beyond repair is counted (`pft-unrecoverable`) and the sound keeps its time.
**Installing.** On Linux the same build installs `synwave-rx`, the Python programs and the command `synwave-tools` (`synwave-tools receiver`,
`synwave-tools player`, ...), whose player uses that `synwave-rx`. `cpack` makes a Debian package of it:

```bash
sudo cmake --install build/native                                     # into /usr/local
(cd build/native && cpack -G DEB) && sudo apt install ./build/native/synwave-tools_*.deb
```

The package depends on Python 3.11 or newer and recommends libfaad2 and NumPy. It starts nothing. It is not signed.

What stays with the Python receiver: the report in full and the audio as received (`--untouched`). It receives no radio. What it takes beside `dablin`
is measured by SYNWAVE-TEST.

## Stream converter

```bash
python -m synwave_tools.convert stream.eti stream.edi                              # ETI to EDI
python -m synwave_tools.convert udp://:12000 record.eti --seconds 60               # record EDI from the network
python -m synwave_tools.convert record.eti udp://192.168.1.20:12000 --to edi-pft   # play it back, 24 ms per frame
python -m synwave_tools.convert tcp://192.168.1.10:9200 cut.edi --skip 100 --frames 500
python -m synwave_tools.convert udp://239.1.2.3:12000 tcp-listen://0.0.0.0:9200    # UDP multicast to TCP clients
python -m synwave_tools.convert stream.edi - --to eti | some-program               # standard output
python -m synwave_tools.convert line.na record.eti                                 # ETI(NA, G.704) to ETI(NI)
python -m synwave_tools.convert stream.eti line.na --to eti-na-5376                # and back
python -m synwave_tools.convert feed.ts record.eti                                 # out of a transport stream
python -m synwave_tools.convert stream.eti udp://239.1.2.3:5004 --to ts-edi        # EDI over MPE in a transport stream
python -m synwave_tools.convert zmq://192.168.1.10:9100 record.eti --seconds 60    # from a ZeroMQ multiplexer
python -m synwave_tools.convert stream.eti zmq-listen://127.0.0.1:9100             # to a ZeroMQ modulator
```

Input and output are a file, `-`, `udp://HOST:PORT`, `tcp://HOST:PORT`, `tcp-listen://[HOST]:PORT`, as output only `ws-listen://[HOST]:PORT`
(each AF packet or frame as one binary WebSocket message; a browser page of another host is refused), as input only `zmq://HOST:PORT` (a ZeroMQ
subscriber) and as output only `zmq-listen://[HOST]:PORT` (a ZeroMQ publisher). Without a host it is `127.0.0.1`: to serve other computers name the
address; every interface is `0.0.0.0`, only when it is written. The same holds for `--listen` of the EDI analyzer, the
inspector and the receiver (`--listen :12000` is local). The kind of input is taken from its first bytes (`--from eti|edi|na|ts` names it); the output is `--to`:

| `--to` | What is written |
|---|---|
| `eti` | ETI(NI), 6144 bytes per frame |
| `eti-streamed`, `eti-framed` | ETI(NI) with the length before each frame (`eti-framed`: a file only) |
| `eti-na`, `eti-na-5376` | ETI(NA, G.704) multiframes, the 5592 or the 5376 byte variant |
| `edi`, `edi-pft` | AF packets, or PFT fragments (`--fec N` of them may be lost, `--fragment` their size) |
| `ts-na` | ETI(NA) 5592 in the packets of one PID (`--pid`, default 1062; `--offset` stuffing bytes per packet, default 12) |
| `ts-edi` | EDI (PFT) over UDP in MPE sections (`--pid`, default 1000; `--address IP:PORT`, default 239.0.0.1:12000) |

A ZeroMQ output is in the message format of the multiplexers and modulators that use ZeroMQ for ETI, four frames in each message; `--to` does not
apply to it.

**Passwords.** The TCP and WebSocket servers give the stream to anybody who reaches them unless `--password-file FILE` is given (off by default; the
password is the first line of the file). A TCP client then sends the line `AUTH password` before it receives anything (the converter itself with
`--input-password-file FILE`); a WebSocket client sends HTTP Basic authentication, with any user name. It is not encryption: password and stream go
as they are, so use it inside a network you trust. The ZeroMQ publisher has no password.

The workflow `Formats` checks ETI(NA), the transport streams and ZeroMQ against [eti-tools](https://github.com/piratfm/eti-tools), odr-dabmux and
odr-dabmod, run as programs on the runner; nothing of them is part of this repository.

**ETI(NA) and transport streams.** An ETI(NA) line is found wherever it starts, also shifted by some bits or inverted, and its Reed-Solomon code
corrects wrong bytes; a frame of more than 5376 bytes of data does not fit in that variant. In a transport stream the first PID with ETI(NA) or with
EDI over MPE is taken (`--pid`, `--address` choose). IP datagrams cut into fragments are not put together. Nothing is received from a tuner: the
transport stream comes from a file or from the network.

| Option | Effect |
|---|---|
| `--skip N`, `--start S` | leaves out the first frames or seconds |
| `--frames N`, `--seconds S` | stops after that much |
| `--realtime`, `--no-realtime` | 24 ms per frame; the default when a file goes to the network |
| `--loop` | starts a file again at its end (the counters of the stream jump there) |
| `--time-now` | ETI to EDI: the whole seconds of the time stamps from the clock of this computer |
| `--wait-client` | with a server output, waits for the first client |
| `--timeout S` | silence that ends a network input (0: never) |

EDI that goes to EDI keeps every TAG item as it came. ETI carries only the fraction of a second of a time stamp: written as EDI without `--time-now`
the seconds count from 0, which is not the time of day. Frames that cannot be read are reported and left out. Exit code 0 without errors in the
input, 1 with them or when no frame was written, 2 when it cannot be done. The signalling channel of the ETI(NA) layer is not read, and the
1 544 kbit/s form of ETI(NA) is not handled.

## Reception page and service multicast

```bash
python -m synwave_tools.reception udp://:12000 --web                                  # the page, on this computer
python -m synwave_tools.reception udp://239.1.2.3:12000 --multicast --send "Radio One" --announce --sdp out
python -m synwave_tools.reception stream.edi --multicast --all --format pcm
python -m synwave_tools.reception udp://:12000 --web --web-control --settings reception.json --password-file pass.txt
```

It receives EDI (or ETI(NI)) without end, from a file, `-`, `udp://`, `tcp://` or `tcp-listen://`, and does two things, **both off unless
asked for**:

- **The page** (`--web [ADDRESS:PORT]`, `127.0.0.1:8080` without it): state of the reception, AF and PFT counters, problems, ensemble, services with
  their dynamic label and picture, and the group of each service, in eight languages. It is read only unless `--web-control` lets it change the
  switches. Labels and pictures are read for the services being sent; `--labels` reads them for every service.
- **Multicast** (`--multicast`, and `--send NAME|SID` or `--all`): one RTP group for each audio service, the first at `--group` (239.69.10.1) and the
  others at the following addresses, port `--port` (5004), TTL 1. Only multicast addresses are accepted.

| `--format` | What each group carries |
|---|---|
| `coded` (default) | the audio as received, not decoded: DAB layer II as payload type 14 (RFC 2250), DAB+ as MP4A-LATM, payload type 96 (RFC 3016) |
| `pcm` | L16, payload type 97, 5 ms packets, at the rate and channels of the service; DAB+ needs libfaad2 |

`--sdp DIR` writes an SDP file for each service being sent (a player opens it); `--announce` also says it with SAP to `224.2.127.254:9875`, and takes
it back at the end. The `pcm` groups can feed SYNWAVE-MEDIA (`input = rtp:239.69.10.1:5004`, `input_format = s16`, its sample rate and channels;
DAB+ sound comes in bursts of 120 ms from the decoder and leaves paced, so keep `target_ms` at 200 or more).

The switches are also in the file of `--settings`, which the page saves; options of the command line win at start:

```json
{"multicast": false, "format": "coded", "group": "239.69.10.1", "port": 5004, "ttl": 1, "interface": "",
 "announce": false, "read_labels": false,
 "services": {"4001": {"send": true, "group": "239.69.20.1", "port": 5004}}}
```

The page can switch the sending, the announcement, the reading of labels, the form and each service; groups, port and TTL are written in the file
or the command line. The password of the page is HTTP Basic, not encryption. Nothing here reads a radio or transmits. Tried on simulated streams only;
no player or network equipment has been measured.

## Finding EDI servers

```bash
python -m synwave_tools.discover 192.168.1.10-20:12000-12003 [--json]
```

Connects by TCP to each address and port given, at most 1024, and only to private, loopback and link local addresses, and names the ensemble and the
services of those that send EDI. It runs only when you run it.

## Audio reader

```bash
python -m synwave_tools.decoder stream.eti --subchannel 1 [--out DIR] [--json] [--strict]
python -m synwave_tools.decoder stream.edi --subchannel 5 --out DIR
python -m synwave_tools.decoder subchannel.bin --bitrate 64 [--codec dab|dab+] [--out DIR]
```

Reads one audio sub-channel, from an ETI(NI) stream, an EDI stream or the bytes written by `--extract` of either analyzer, and tells DAB from
DAB+ by its frames. With `--out` it writes `dls.txt` (the dynamic label with its DL Plus tags), the pictures of the MOT slideshow, `report.json`
and:

- **DAB** (MPEG layer II, 48 and 24 kHz): `audio.wav`, decoded here. The frame CRC is checked; a damaged frame becomes silence of the same length.
- **DAB+**: `access_units.bin` (each access unit after its length in two bytes) and `audio.loas`, the same units framed for an AAC decoder. The
  audio super frames are corrected with their Reed-Solomon code (up to five wrong bytes in each code word) and the Fire code, the header and the
  CRC of every access unit are checked. **The AAC sound is not decoded here.** To get `audio.wav`, name a decoder of your own that reads LOAS
  and can do frames of 960 samples, with `{input}` and `{output}` where the two files go; it is run without a shell:

```bash
python -m synwave_tools.decoder stream.eti --subchannel 1 --out DIR --aac-command "ffmpeg -y -f loas -i {input} {output}"
```

Exit codes as for the analyzers. The layer II decoder is plain Python and takes about as long as the sound or more. Other limits: MOT in header
mode only (no directory mode), one X-PAD programme per sub-channel, the scale factor CRC of DAB is not checked, and only the DL Plus content types for title and artist have names (the others are shown by number).

Written from ETSI TS 102 563, EN 300 401, TS 102 980, EN 301 234 and TS 101 499 and the layer II audio standards ISO/IEC 11172-3 and 13818-3,
whose tables it holds. Its sound has been compared with that of ffmpeg on streams made by twolame and SYNWAVE; no broadcast recording and no
receiver.

## Software receiver

```bash
python -m synwave_tools.receiver stream.eti --list
python -m synwave_tools.receiver stream.edi --service "Radio One" --wav radio.wav --out DIR --meter
some-source | python -m synwave_tools.receiver - --service 4001 --pcm - | aplay -f S16_LE -r 48000 -c 2
python -m synwave_tools.receiver --listen 127.0.0.1:12000 --service 4001 --wav - > radio.wav
```

It receives a programme of a multiplex stream, not of the air. The input is ETI(NI) or EDI (AF and PFT), from a file, standard input or UDP, and is
read as it arrives. The service is named by its label or hexadecimal identifier (`--service`), by its sub-channel (`--subchannel`), or is the only
one there is (`--first`: the first one); `--component 1` takes its secondary audio. `--wav` and `--pcm` write the sound (`-`: standard output, and
then all text goes to standard error), `--untouched` the audio as received (MP2 frames, or LOAS for DAB+), `--out` the dynamic label, the pictures
of the slideshow and `report.json`, and `--meter SECONDS` shows peak and RMS level of each channel. Frames that are missing become silence.

DAB (layer II) is decoded by this repository. **The AAC sound of DAB+ needs libfaad2** (`apt install libfaad2`, GPL-2.0-or-later; `SYNWAVE_FAAD`
names another file of it). Without it the services, labels and pictures are still read, and asking for sound is an error. AAC may need a patent
licence where you use it. The layer II decoder uses NumPy when the system has it (`apt install python3-numpy`): without it the samples are the
same, but plain Python is several times slower and may not keep up with real time on a small computer.

It is not a radio receiver: nothing here reads a tuner or IQ samples. It has no window, does not set a volume and does not play by itself. Secondary
data services, programme types and announcements are not shown.

## Log check

```bash
python -m synwave_tools.records --core ../SYNWAVE-CORE --schema event log.jsonl
```

One JSON document per line, checked against a schema of the SYNWAVE-CORE checkout given. Events are also checked for sequence numbers that go back or
skip within one source and boot.
