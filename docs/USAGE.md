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

## DAB+ reader

```bash
python -m synwave_tools.decoder stream.eti --subchannel 1 [--out DIR] [--json] [--strict]
python -m synwave_tools.decoder subchannel.bin --bitrate 64 [--out DIR] [--json] [--strict]
```

Reads one DAB+ sub-channel, from an ETI(NI) stream or from the bytes written by `--extract` of either analyzer. It finds the audio super frames,
corrects them with their Reed-Solomon code (up to five wrong bytes in each code word), checks the Fire code, the header and the CRC of every access
unit, and reads the programme associated data: the dynamic label (DLS) with its DL Plus tags and the MOT slideshow. With `--out` it writes
`access_units.bin` (each access unit after its length in two bytes), `dls.txt`, the pictures and `report.json`. Exit codes as for the analyzers.

**It does not decode audio.** AAC (DAB+) needs the tables of ISO/IEC 14496-3 and MPEG layer II (DAB) those of ISO/IEC 11172-3, which are not part
of this repository, so no sound and no WAV file come out and DAB sub-channels are not read. Other limits: MOT in header mode only (no directory
mode), one X-PAD programme per sub-channel, EBU Latin labels are shown only for the characters it shares with ASCII, and only the DL Plus content
types for title and artist have names (the others are shown by number).

Written from ETSI TS 102 563, EN 300 401, TS 102 980, EN 301 234 and TS 101 499. It has only met streams made by SYNWAVE and by its own tests.

## Log check

```bash
python -m synwave_tools.records --core ../SYNWAVE-CORE --schema event log.jsonl
```

One JSON document per line, checked against a schema of the SYNWAVE-CORE checkout given. Events are also checked for sequence numbers that go back or
skip within one source and boot.
