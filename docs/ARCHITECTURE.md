# SYNWAVE-TOOLS architecture

Developer tools: validators, diagnostics, log analysis and laboratory helpers.

No product component depends on them at run time.

Flow: Checkouts (manifests) -> SYNWAVE-TOOLS (validators) -> Developer (report).

## Today

A command that reads the manifest of every SYNWAVE checkout next to it and reports versions and problems, with tests.

![Architecture](../images/architecture.svg)
