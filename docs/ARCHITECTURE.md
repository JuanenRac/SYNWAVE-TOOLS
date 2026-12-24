# SYNWAVE-TOOLS architecture

Developer tools: validators, diagnostics, log analysis and laboratory helpers.

No product component depends on them at run time.

Flow: Checkouts (manifests) -> SYNWAVE-TOOLS (validators) -> Developer (report).

## Today

A command that reads the manifest of every SYNWAVE checkout next to it and reports versions and problems, with tests. It also has a frequency plan calculator and a checker of log records against the schema of SYNWAVE-CORE. Two analyzers read DAB ETI(NI) and EDI streams; they share nothing with the code that makes the streams, so they can check it. An audio reader takes one sub-channel from ETI or EDI: DAB sound to WAV, the DAB+ audio super frames and access units (AAC sound only through a decoder you provide), the dynamic label and the slideshow. A software receiver (no radio) lists the services of an ETI or EDI stream, plays one to WAV or standard output (the AAC of DAB+ through libfaad2 of the system), with its label, its slideshow and a level meter.

![Architecture](../images/architecture.svg)
