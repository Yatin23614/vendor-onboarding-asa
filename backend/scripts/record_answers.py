"""Save the LLM's stored readings of the sample documents as the recorded answers.

    python -m scripts.warm_cache          (reads any sample document not yet stored, slowly)
    python -m scripts.record_answers      (writes tests/fixtures/llm_answers.json)

The recorded answers are what the tests, scripts.compare_read_modes and the Docker image's demo use
instead of calling the LLM. Only answers for the current samples, model and prompt are written.
"""

import json
from pathlib import Path

from app import extract, llm, samples

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "llm_answers.json"


def main():
    client = llm.client_from_env()
    model = client.model if client else llm.GEMINI_DEFAULT_MODEL
    stored = extract.stored_answers()
    out, missing = {}, []
    for path in sorted(samples.SAMPLES.glob("*/*.pdf")):
        key = extract.cache_key_for(extract.sha256(path), model)
        if key in stored:
            out[key] = stored[key]
        else:
            missing.append(path.relative_to(samples.SAMPLES))
    FIXTURE.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(out)} recorded answers written to {FIXTURE.relative_to(FIXTURE.parents[2])}")
    for path in missing:
        print(f"  not stored yet (run scripts.warm_cache): {path}")


if __name__ == "__main__":
    main()
