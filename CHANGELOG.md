# Changelog

All notable changes to this project are documented here.

## [Unreleased]

- Project manifest: maturity `functional` and evidence `simulator`, shown by the README files and the banner. Tried with automated tests and simulation, not on real hardware.

### Added

- The package build gives one installable package for arm64 and one for amd64 (`tools/make_package.py`), now with the native receiver `synwave-rx` beside the Python programs.

## [0.0.7] - Installable package with the native receiver

- Player: the sound, the dynamic label, the pictures and the level come from the native receiver `synwave-rx` when the computer has it
  (`SYNWAVE_RX` or the `PATH`); `--decoder auto|native|python` chooses. ETI(NI), EDI and PFT with losses, from a file or live.
- Player: a live EDI stream taken up after the list of services starts again at a whole packet when `synwave-rx` decodes it.
- `cmake --install` of `src/native` also installs the Python programs and the command `synwave-tools`; `cpack` makes a Debian package of the
  whole receiver.
- `synwave-rx`: the line that names a slideshow picture is written once its file is whole.
- CI: the Debian package is built, installed and used on x86-64 and ARM64.
- CI: reception from end to end with a simulated tuner (modulator, I/Q with noise and a frequency error, demodulator, `synwave-rx` and the
  player), with no radio.
- CI: processor time and memory of the player with each decoder (`tools/player_speed.py`).
- CI: the ETI(NA), transport stream and ZeroMQ comparison lines the frames up by their count, so a frame that another program writes twice no
  longer makes it fail at random.

## [0.0.6] - Native receiver with error repair, UDP input and DL Plus

- `synwave-rx`: PFT fragments that are lost are restored with Reed-Solomon; a packet beyond repair is counted and the sound keeps its time.
- `synwave-rx`: EDI over UDP (`udp://[HOST]:PORT`, also multicast, `--timeout`); without a host only this computer is listened on.
- `synwave-rx`: the DL Plus tags of the dynamic label (title, artist and the others by number).
- Package build (started by hand): the tools part of the compute module as a package that, once signed and published with a release, Studio can install and take back.
- Native receiver `synwave-rx` (`src/native`, C): ETI(NI) and EDI in, DAB layer II and DAB+ (libfaad2 when installed) out as WAV or raw samples,
  dynamic label and slideshow, also from a pipe. A separate program that nothing starts by itself; the receiver in Python stays as it is.
- Player: `-` receives standard input live (for example the frames of a demodulator), one listener at a time.
- CI: `synwave-rx` is built and tested with the sanitizers on x86-64 and ARM64, and compared with the Python receiver and `dablin` through the real libfaad2.
- Inspector and EDI analyzer: an EDI file is read a block at a time, so the memory no longer grows with its size; the inspector with only a file
  does not load the option parser.
- Screenshots of the README taken again from the current programs.
- README (eight languages): the player in a web browser.

## [0.0.5] - Web player and faster analyzers and receiver

### Added

- Player (`synwave_tools.player`): a page in eight languages that lists the services of an ETI or EDI stream and plays one in the browser, with its
  label, picture and level. A separate command (nothing starts it), local unless an address is written, optional password.
- Workflow `Reference compare`: prints the time and memory of the inspector and of etisnoop on the same streams.

### Changed

- Analyzers several times faster with the same reports: the CRC is computed by the standard library (`binascii`), a FIG that repeats is decoded once,
  and less is loaded at start.
- Software receiver: less processor time with the same sound: faster layer II reading and synthesis, level meter with NumPy when the system has it,
  and Reed-Solomon of DAB+ checks the parity first (Fire code from a table).

## [0.0.4] - Reception of EDI and ETI and multicast of each service

- README (eight languages) and architecture page: what the repository does today and the current number of automated tests.
- CI: a push starts the workflow only on `main`, so a pull request is checked once.
- Receivers and servers bind 127.0.0.1 unless an address is written (every interface only with `0.0.0.0`), now also when the empty address
  reaches the socket code directly; a multicast receiver refuses what is not a group. The command line already behaved so; the help says it.
- Workflow `Formats`: eti-tools reads the ETI(NA), the transport streams and the MPE the converter writes (also with bytes lost, which its
  error correction restores) and writes a transport stream it reads; odr-dabmux publishes to it over ZeroMQ and odr-dabmod (built on the
  runner with its ZeroMQ input) subscribes to it
  (simulated data).
- Workflow `Convert` no longer fails by chance: the last EDI packet odr-dabmux may leave half sent is not counted, the two programs that do not
  give the same bytes every time (odr-dabmod) is compared with a tolerance, the sound asked of dablin is no longer longer than what it gives
  for some ensembles, and the converter says which port it listens on
  so that nothing is sent before it does.
- Stream converter: ETI(NA, G.704), both variants (5592 and 5376), is read and written; a line is found wherever it starts, also shifted by bits or
  inverted, and its Reed-Solomon code corrects wrong bytes.
- Stream converter: MPEG transport streams are read and written, with ETI(NA) in the packets of a PID or EDI over UDP in MPE sections.
- Stream converter: ZeroMQ is read and written (subscriber and publisher, without a library), in the message format of multiplexers and
  modulators that use it for ETI.
- The TCP and WebSocket servers of the converter can ask for a password (`--password-file`); it is off unless a file is given, and it is not
  encryption.
- A multicast input binds to its group only (on Windows to the interface that leads to it) instead of to every address of the computer.

### Added

- A reception command (`synwave_tools.reception`) that receives EDI or ETI without end and serves a page in eight languages with the state, the
  counters, the problems and the services with their label and picture (off unless `--web`; read only unless `--web-control`; optional password).
- Service multicast: one RTP group for each audio service, as received (MPA or MP4A-LATM) or decoded to L16, with SDP files and SAP
  announcements. All of it is off unless switched on, in the command line, the settings file or the page.

## [0.0.3] - ETI and EDI receive, convert, record and replay

- Stream converter (`python -m synwave_tools.convert`): receives, converts, cuts, records and replays multiplex streams. ETI(NI) raw, streamed
  and framed, and EDI as AF packets or PFT fragments with Reed-Solomon protection, from and to files, standard input and output, UDP (also
  multicast), TCP as client or server and a WebSocket server; playback keeps 24 ms per frame and can loop. A server without a host listens on
  127.0.0.1 only; nothing is sent unless an output is given.
- EDI finder (`python -m synwave_tools.discover`): looks for EDI servers (TCP) at the local addresses and ports given and names their ensembles
  and services.
- Workflow `Convert`: streams of odr-dabmux are converted and compared, and dablin and odr-dabmod read what the converter writes (simulated data).
- Software receiver and audio reader: DAB (layer II) sound is decoded several times faster when the system has NumPy (`python3-numpy`), with the
  same samples; without NumPy they work as before. Workflow `Receiver` measures it on arm64.
- Software receiver (`python -m synwave_tools.receiver`) for ETI(NI) and EDI streams, no radio: list of services, choice by name, identifier or
  sub-channel, DAB (layer II) and DAB+ sound to WAV, raw samples or standard output, the audio as received (`--untouched`), dynamic label,
  slideshow and a level meter; input from a file, standard input or EDI over UDP, read as it arrives. The AAC sound of DAB+ is decoded by
  libfaad2 (GPL-2.0-or-later) when the system has it; nothing of it is part of the repository.
- Workflow `Receiver`: the sound of AAC LC, layer II, HE-AAC and HE-AAC v2 services of one ensemble is compared with what dablin decodes (simulated
  signals).
- Stream inspector (`python -m synwave_tools.inspector`): ETI(NI), also streamed and framed, EDI from a file, UDP or TCP, and FIC dumps. It decodes
  the FIGs that describe a multiplex, FIG 1 and FIG 2 labels, gives services, components, protection, time stamps, repetition of each FIG and the
  errors, as text or JSON.
- Workflow `Reference compare`: the inspector and etisnoop read the same ETI files and the values both name must agree (simulated data).
- Labels of the stream analyzers use the whole EBU Latin table; FIGs about other ensembles and about the next configuration no longer change the
  description of this one.
- Analyzers: the size, bit rate and protection of sub-channels with unequal error protection are checked, and they count for the capacity.
- Audio reader and receiver: dynamic labels in EBU Latin use the whole table.
- DAB audio reader: an X-PAD field without contents indicators is read at the full length of the field before it, so a slide sent that way (ODR-PadEnc does) is received; before, its data was cut and the picture never arrived.

## [0.0.2] - DAB audio decoder and safer analyzers

- README (eight languages): the audio reader (DAB to WAV, DAB+ access units, EDI input), and the number of automated tests of the CI.
- Analyzers: a PFT packet with a number or size of Reed-Solomon chunks that no sender produces is given up at once, and a damaged EDI file is read in one pass; before, one crafted datagram or file could keep the analyzer busy for minutes.
- Analyzers: control characters in the labels of a stream are shown as blanks in the text report.
- Audio reader (`python -m synwave_tools.decoder`, before the DAB+ reader): DAB programmes (MPEG layer II, 48 and 24 kHz) are decoded to
  `audio.wav` by a decoder of this repository, with the frame CRC and the label and slideshow of their PAD; EDI streams are read as well as
  ETI ones. DAB+ access units are also written as `audio.loas`, and `--aac-command` gives them to an AAC decoder that you provide; no AAC
  decoding is part of the repository.
- Workflow `Chain`: the sound of DAB and DAB+ sub-channels taken from ETI and EDI is checked against `twolame` and `ffmpeg`, installed only on
  the runner (simulated signals).
- Workflow `Chain`: the DAB+ super frames that `synwave-dabframes` makes with the label of a metadata file and the slideshow of a
  folder are read back with the DAB+ reader (simulated data).
- README (eight languages): the stream analyzers and the DAB+ reader under what is here today and the number of automated tests.
- Workflow `Chain`: test access units in DAB+ super frames and test Layer II frames also go through the multiplexer and come back
  byte by byte, and the reader corrects five wrong bytes in every Reed-Solomon word and reports six (simulated data, no audio).

### Fixed

- ETI analyzer: the time stamp (TIST) is read after its reserved byte `FF`, as ETS 300 799 maps it in table C.2. It was read one byte early.

### Added

- Analyzer of ETI(NI) streams (`python -m synwave_tools.eti`): frame synchronisation, both CRCs, lengths and padding, frame count and phase, time
  stamps (TIST), the FIC (FIB CRCs, FIG 0 and the labels) and whether the sub-channels, services and protection it describes agree with the frames.
  Text and JSON report, exit codes for CI, and the bytes of one sub-channel can be written to a file.
- Analyzer of EDI streams (`python -m synwave_tools.edi`): AF packets, TAG and DETI items, PFT fragments with Reed-Solomon restoration of lost ones,
  lost, repeated and late packets and time stamps; from a file or from UDP datagrams.
- Workflow `MUX output`: builds `synwave-muxd` of SYNWAVE-MUX and reads its ETI file, EDI file and EDI over UDP with the analyzers (simulated data).
- Tests of both analyzers with invented multiplexes, damaged and random input.
- Workflow `MUX output`: the EDI stream is also read after `synwave-ediforward` of SYNWAVE-MUX has sent it on (simulated data).
- DAB+ reader (`python -m synwave_tools.decoder`): audio super frames with Reed-Solomon correction, Fire code, header and access unit CRCs, the
  dynamic label with DL Plus and the MOT slideshow, written to files, with a text and a JSON report. Audio is not decoded: that needs the tables of
  the ISO audio standards.
- EDI analyzer: `--extract` writes the bytes of one sub-channel, as the ETI analyzer does.
- Workflow `Chain`: encoder, multiplexer, ETI and EDI, analyzers and DAB+ reader, compared byte by byte (simulated data).

- README (eight languages): the quick facts give the number of automated tests. The list of repositories includes SYNWAVE-IOS.

### Changed

- The project manifest and the texts of the README files (eight languages) describe what the repository does today in place of calling it a skeleton.
- README screenshot of the manifest scan taken again with the current repositories, SYNWAVE-IOS included.

## [0.0.1] - Frequency plan calculator and log checker

- Repository skeleton: Command that reads the manifests of the SYNWAVE checkouts and reports problems; tests.

### Fixed

- The frequency plan refuses a number too large for a float (in the profile or in the variants file) with its error code instead of ending with a traceback.
- The manifest scan turns the name, the version and the maturity into text, so a manifest that holds a number, a null or a list in one of them no longer breaks the printed table; covered by a test.
- The manifest scan treats a manifest that is valid JSON but not an object as invalid and keeps scanning the other checkouts; regression test.

### Added

- Tests of the exact band and bandwidth limits, of cut and damaged inputs, of seeded losses in an event log and of the exit code of the repository listing.
- Documentation of the tests (`docs/TESTING.md`).
- Frequency plan calculator (`python -m synwave_tools.frequency_plan`): where the carriers of a profile, their images, harmonics and third order products fall, with BLOCK and WARNING findings; the converter figures are read from a private file outside the repository. Calculation only, never "validated"; host tests.
- Log checker (`python -m synwave_tools.records`): JSON records, one per line, against a schema read from a SYNWAVE-CORE checkout, and missing or repeated event sequence numbers.
- Screenshots in the README files (`docs/screenshots`), with `tools/screenshots.py` and the `Screenshots` workflow that take them again. They show the real output over the manifests of the public repositories.
- Tests for the manifest scan: unreadable, truncated, binary and incomplete manifests, name mismatch, ignored entries, missing folder and ordering.

### Changed

- README (eight languages) brought up to date from the shared sources: what is here today and the features row of the status table now say what is in the repository.
- The name and e-mail of the author are now in the file headers and in an author section of the README in the eight languages.
- README (eight languages): SYNWAVE-UPDATER added to the related repositories.
- The workflows use the newer pinned versions of the actions they call.
