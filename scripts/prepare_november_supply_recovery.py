#!/usr/bin/env python3
"""Stage the exact five approved November 2026 Actions archives for a guarded append."""
import argparse
import hashlib
import io
import json
import zipfile
from pathlib import Path

ARTIFACTS = {
    26: (15197799550, "0354e30c3234dd061c4c4b5855669613bb568256bde777a7c3d810aea1e351fa"),
    27: (15262446088, "af56278d1ebcc044ea2f6da32e7fef313d4970afa05f5950c2183812532c8137"),
    28: (15309818497, "067dacc85f99f19b104ad9833a3e10efe78a48fce2cbffff3b5f5b5527d759b2"),
    29: (15386237396, "fb7b335346d64dd51c54bdee47883cc778536dae4e5940676001d8c09abdd985"),
    30: (15541694055, "1c02cebec8f198f8cc760f0c5d1d0d2d3872410332f80450d9498c714b3a1ac8"),
}

def stage(source, output):
    boundaries, rows = {}, []
    for day, (_, digest) in ARTIFACTS.items():
        date = f"2026-11-{day}"
        data = (source / f"Talvoryn-NEAR-supply-{date}.zip").read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Archive checksum mismatch for {date}")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            daily = json.loads(archive.read("supply-daily.json"))
            validation = json.loads(archive.read("supply-validation.json"))
        if (validation.get("allBlockchainChecksPassed") is not True
                or validation.get("dailySupplyConservation") != "passed"
                or daily.get("dailyMonthlyReconciliation") != "passed"
                or [row["date"] for row in daily["daily"]] != [date]):
            raise ValueError(f"Staging validation failed for {date}")
        row = daily["daily"][0]
        if rows and rows[-1]["endBlock"] != row["startBlock"]:
            raise ValueError(f"Discontinuous staging block chain on {date}")
        for key, value in daily["boundaries"].items():
            if key in boundaries and boundaries[key] != value:
                raise ValueError(f"Conflicting UTC boundary on {key}")
            boundaries[key] = value
        rows.append(row)
    output.mkdir(parents=True, exist_ok=True)
    (output / "supply-daily.json").write_text(json.dumps({
        "daily": rows, "boundaries": boundaries, "dailyMonthlyReconciliation": "passed",
    }))
    (output / "supply-validation.json").write_text(json.dumps({
        "allBlockchainChecksPassed": True, "dailySupplyConservation": "passed",
        "source": "Verified GitHub Actions archives pinned by SHA-256",
    }))

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path)
    parser.add_argument("--output", type=Path, default=Path("dist/data"))
    args = parser.parse_args()
    stage(args.archives, args.output)
    print("Staged verified November 26–30; no write was attempted")
