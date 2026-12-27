import argparse
import json
from hashlib import sha256
from pathlib import Path

from pydantic import ValidationError

from spacefit.domain.quality import QualityBatch, evaluate


def assess(path: Path) -> dict:
    if path.stat().st_size > 8 * 1024**2:
        raise ValueError("Слишком большой протокол")
    batch = QualityBatch.model_validate_json(path.read_bytes())
    summary = evaluate(batch)
    return {
        "version": batch.version,
        "artifact": batch.artifact,
        "synthetic": batch.synthetic,
        "protocol": batch.protocol,
        "digest": sha256(batch.model_dump_json(by_alias=True).encode()).hexdigest(),
        "results": [row.model_dump(by_alias=True) for row in summary],
        "qualified": [row.source for row in summary if row.passed and not batch.synthetic],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--require", choices=("pdf", "scan", "photo"), action="append", default=[])
    args = parser.parse_args()
    try:
        result = assess(args.input)
    except ValidationError as error:
        parser.error(str([item["loc"] for item in error.errors()[:10]]))
    text = json.dumps(result, indent=2, allow_nan=False)
    if args.output:
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(text + "\n")
    else:
        print(text)
    if set(args.require) - set(result["qualified"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
