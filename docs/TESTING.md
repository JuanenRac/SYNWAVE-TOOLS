# Testing SYNWAVE-TOOLS

```bash
./build-test.sh      # Linux, macOS
build-test.bat       # Windows
```

| Files | What they cover |
|---|---|
| `test_manifests*.py` | scan of the repository manifests, also damaged ones |
| `test_frequency_plan.py` | arithmetic of a frequency plan, with invented converter figures |
| `test_eti.py`, `test_edi.py` | analyzers, with the invented multiplexes of `dab_samples.py`, also damaged and random input |
| `test_records.py` | check of record files |

The workflow `MUX output` also reads the output of `synwave-muxd` of SYNWAVE-MUX with the analyzers.

No tool talks to hardware.
