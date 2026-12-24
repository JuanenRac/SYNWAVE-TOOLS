# SYNWAVE-TOOLS architecture

Developer tools: validators, diagnostics, log analysis and laboratory helpers.

No product component depends on them at run time.

Flow: Checkouts (manifests) -> SYNWAVE-TOOLS (validators) -> Developer (report).

## Today

A command that reads the manifest of every SYNWAVE checkout next to it and reports versions and problems, with tests. It also has a frequency plan calculator and a checker of log records against the schema of SYNWAVE-CORE. Two analyzers read DAB ETI(NI) and EDI streams; they share nothing with the code that makes the streams, so they can check it. A reader of DAB+ sub-channels checks the audio super frames and takes out the dynamic label and the slideshow; it does not decode audio.

![Architecture](../images/architecture.svg)
