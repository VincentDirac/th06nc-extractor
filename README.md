# th06 New Classic resource tools

The original game files remain under `data/`. Extracted resources are kept in
`extracted/`, and type-organized copies are in `extracted-organized/`.

## Main workflow

```powershell
.\.venv\Scripts\python.exe .\extract_pkgl.py .\data\th06CM.dat .\extracted\th06CM
.\.venv\Scripts\python.exe .\extract_exe_resources.py .\th06nc.exe
.\.venv\Scripts\python.exe .\organize_extracted.py
.\.venv\Scripts\python.exe .\audit_resources.py
```

`extract_pkgl.py` handles the PKGL index, resource XOR layer, and Zstandard
payloads. `audit_resources.py` checks every DAT manifest against both extracted
directories and compares the embedded resource list from `th06nc.exe`.

## Derived data

- `decode_msgpack.py`: convert MessagePack resources to JSON.
- `split_localization.py`: split localization JSON into one file per language.
- `make_ja_zh_table.py`: create the Japanese/Simplified Chinese table.

The report `resource-audit.json` is a generated artifact. The only EXE path not
currently represented by a DAT or external file is the legacy-looking
`data/etama.anm` entry.
