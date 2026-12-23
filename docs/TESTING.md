# Testing SYNWAVE-TOOLS

```bash
./build-test.sh      # Linux, macOS
build-test.bat       # Windows
```

| Files | What they cover |
|---|---|
| `test_manifests*.py` | scan of the repository manifests, also damaged ones |
| `test_frequency_plan.py` | arithmetic of a frequency plan, with invented converter figures |
| `test_records.py` | check of record files |

No tool talks to hardware.
