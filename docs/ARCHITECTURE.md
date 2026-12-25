# SYNWAVE-TOOLS architecture

Developer tools: validators, diagnostics, log analysis and laboratory helpers.

No product component depends on them at run time.

Flow: Checkouts (manifests) -> SYNWAVE-TOOLS (validators) -> Developer (report).

## Today

A command that reads the manifest of every SYNWAVE checkout next to it and reports versions and problems, with tests. It also has a frequency plan calculator and a checker of log records against the schema of SYNWAVE-CORE. Two analyzers read DAB ETI(NI) and EDI streams; they share nothing with the code that makes the streams, so they can check it. An audio reader takes one sub-channel from ETI or EDI: DAB sound to WAV, the DAB+ audio super frames and access units (AAC sound only through a decoder you provide), the dynamic label and the slideshow. A stream inspector goes through ETI or EDI and gives everything the FIC says (services, labels, components, protection, signalling), how often each FIG comes and the errors, as text or JSON; in CI its reading is compared with that of etisnoop. A software receiver (no radio) lists the services of an ETI or EDI stream, plays one to WAV or standard output (the AAC of DAB+ through libfaad2 of the system), with its label, its slideshow and a level meter. A stream converter receives, converts, cuts, records and replays ETI (raw, streamed, framed) and EDI (AF and PFT with error protection) over files, UDP, TCP and WebSocket with the rhythm of the multiplex, and a finder names the EDI servers of the local network; in CI it is checked against odr-dabmux, dablin and odr-dabmod.

The converter also reads and writes ETI(NA), MPEG transport streams and ZeroMQ. Its servers listen on this computer only unless an address is written, and can ask for a password (off unless set; it is not encryption). Tried on simulated data only.

A player (`python -m synwave_tools.player`, from release 0.0.5) shows the services of an ETI or EDI stream in a web page in eight languages and plays one in the browser, with its label, picture and level. Nothing starts it by itself and it listens on this computer only unless an address is written; a password can be asked for.

![Architecture](../images/architecture.svg)
