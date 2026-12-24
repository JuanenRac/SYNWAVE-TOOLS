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

## Stream converter

```bash
python -m synwave_tools.convert stream.eti stream.edi                              # ETI to EDI
python -m synwave_tools.convert udp://:12000 record.eti --seconds 60               # record EDI from the network
python -m synwave_tools.convert record.eti udp://192.168.1.20:12000 --to edi-pft   # play it back, 24 ms per frame
python -m synwave_tools.convert tcp://192.168.1.10:9200 cut.edi --skip 100 --frames 500
python -m synwave_tools.convert udp://239.1.2.3:12000 tcp-listen://0.0.0.0:9200    # UDP multicast to TCP clients
python -m synwave_tools.convert stream.edi - --to eti | some-program               # standard output
```

Input and output are a file, `-`, `udp://HOST:PORT`, `tcp://HOST:PORT`, `tcp-listen://[HOST]:PORT` or, as output only, `ws-listen://[HOST]:PORT`
(each AF packet or frame as one binary WebSocket message; a browser page of another host is refused). Without a host it is `127.0.0.1`: to serve
other computers name the address, and remember that these servers have no password. The kind of input is taken from its first bytes; the output is
`--to eti` (raw, 6144 bytes per frame), `eti-streamed`, `eti-framed` (a file only), `edi` (AF packets) or `edi-pft` (PFT fragments; `--fec N` of
them may be lost, `--fragment` their size).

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
input, 1 with them or when no frame was written, 2 when it cannot be done. ETI in its G.704 (NA) form, EDI or ETI over MPEG-TS and ZeroMQ are not
read or written.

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
