"""Reads every sample document once with the LLM, slowly, so demo runs are served from the cache.

    python -m scripts.warm_cache      (from backend/)

Free-tier LLM keys allow only a few requests a minute. Run this before a demo; documents that
are already cached are skipped.
"""

import json
import time

from app import extract, samples


def main():
    for folder in sorted(p for p in samples.SAMPLES.iterdir() if p.is_dir()):
        declared = {}
        for name in ("submission.json", "resubmission.json"):
            if (folder / name).exists():
                for doc_type, filename in json.loads((folder / name).read_text()).get("documents", {}).items():
                    declared[filename] = doc_type
        for filename, doc_type in sorted(declared.items()):
            for attempt in range(3):
                result = extract.extract(folder / filename, doc_type)
                if result["cached"] or result["method"].startswith("llm"):
                    break
                time.sleep(15)
            print(f"{folder.name}/{filename}: {result['method']}{' (cached)' if result['cached'] else ''}")
            if not result["cached"]:
                time.sleep(4)


if __name__ == "__main__":
    main()
