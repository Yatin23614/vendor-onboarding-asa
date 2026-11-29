"""Ready-made submissions for the demo: backend/samples/<name>/{meta.json, submission.json, *.pdf}."""

import json
from pathlib import Path

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def list_samples() -> list[dict]:
    out = []
    for folder in sorted(p for p in SAMPLES.iterdir() if (p / "meta.json").exists()):
        meta = json.loads((folder / "meta.json").read_text())
        out.append({"name": folder.name, **meta})
    return sorted(out, key=lambda s: s.get("order", 99))


def load(name: str) -> tuple[dict, dict[str, tuple[str, bytes]]]:
    folder = SAMPLES / name
    if not (folder / "submission.json").exists() or folder.parent != SAMPLES:
        raise LookupError(name)
    submission = json.loads((folder / "submission.json").read_text())
    files = {doc_type: (filename, (folder / filename).read_bytes())
             for doc_type, filename in (submission.pop("documents", {}) or {}).items()}
    return submission, files


def load_patch(name: str) -> tuple[dict, dict[str, tuple[str, bytes]]] | None:
    """The corrected details a sample vendor sends back after being asked (for the resubmission demo)."""
    folder = SAMPLES / name
    patch_file = folder / "resubmission.json"
    if not patch_file.exists():
        return None
    patch = json.loads(patch_file.read_text())
    files = {doc_type: (filename, (folder / filename).read_bytes())
             for doc_type, filename in (patch.pop("documents", {}) or {}).items()}
    return patch, files
