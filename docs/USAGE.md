# Commands

All run from a checkout with `PYTHONPATH=src`. None of them talks to hardware.

## Frequency plan

```bash
python -m synwave_tools.frequency_plan profile.json [--json]
```

```json
{"variant": "ECO", "carriers": [{"mode": "FM", "frequency_mhz": 98.0}]}
```

It gives, for each carrier, the baseband and oscillator figures and the DAC replica (for the ECO variant also the modulator image), and names the
products that fall on a carrier, in the other band or in the aeronautical band. `BLOCK` (exit code 1) refuses the plan: outside the band, carriers on top of
each other, FM and DAB together with the ECO variant, or more bandwidth than the digital filters pass. `WARNING` names a product to measure. It is
arithmetic over data sheet figures, so no plan is reported as validated.

## Log check

```bash
python -m synwave_tools.records --core ../SYNWAVE-CORE --schema event log.jsonl
```

One JSON document per line, checked against a schema of the SYNWAVE-CORE checkout given. Events are also checked for sequence numbers that go back or
skip within one source and boot.
