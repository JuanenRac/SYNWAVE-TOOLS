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
| `test_decoder.py` | DAB+ reader: Reed-Solomon, damaged super frames, labels, DL Plus and slideshow, built by `dabplus_samples.py`; random input |
| `test_records.py` | check of record files |

The workflow `MUX output` also reads the output of `synwave-muxd` of SYNWAVE-MUX with the analyzers.

The workflow `Chain` builds `synwave-encoderd` of SYNWAVE-ENCODER and `synwave-muxd`, feeds the first into the second and compares, byte by byte,
the sub-channel read back from the ETI and EDI files with what the encoder wrote, then the label, the tags and the picture read by the DAB+ reader
with what was given to the encoder (`tools/chain_check.py`). The audio is silence: there is no audio codec, so no sound is compared. It also puts test access units in DAB+ super frames and test Layer II frames (made by `synwave-dabframes`) through the multiplexer, compares both sub-channels byte by byte, and checks that five wrong bytes in every Reed-Solomon word are corrected and six are reported. Last, `synwave-dabframes` takes the label from the metadata of what is playing and a picture from a folder, puts them in DAB+ super frames (of silence and of test access units) and the reader must give both back.

No tool talks to hardware.
