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
python -m synwave_tools.edi stream.edi [--json] [--strict]
python -m synwave_tools.edi --listen 127.0.0.1:12000 --datagrams 500 [--timeout 5]
```

A file holds AF packets and PFT fragments one after another. It does the same FIC and sub-channel checks as the ETI analyzer and counts lost,
repeated and late AF packets and PFT packets. Fragments lost in transport are restored with the Reed-Solomon parity when there is enough of it (a
warning). Wrong bytes at unknown places are reported, not corrected. Only the DETI protocol; TCF files and capture files are not read.

Both analyzers were written from the ETSI specifications (ETS 300 799, EN 300 401, TS 102 821, TS 102 693). They have only met streams made by
SYNWAVE and by their own tests: they are not a conformance certificate, and they say nothing about radio signals or hardware.

## Log check

```bash
python -m synwave_tools.records --core ../SYNWAVE-CORE --schema event log.jsonl
```

One JSON document per line, checked against a schema of the SYNWAVE-CORE checkout given. Events are also checked for sequence numbers that go back or
skip within one source and boot.
