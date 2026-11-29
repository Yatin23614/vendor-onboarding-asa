"""Run every sample in both read orders and write the result to backend/models/local_first_reading.json.

    cd backend && ../.venv/bin/python -m scripts.compare_read_modes

Local-first reading is only the default while every scenario gives identical decisions (ADR-0002).
"""

import datetime

from app import readmodes
from app.ml.cards import Card, save_card


def main():
    report = readmodes.compare()
    all_same = report["identical"] == len(report["scenarios"]) and report["unrecorded_llm_calls"] == 0
    escalations: dict[str, int] = {}
    for s in report["scenarios"]:
        for attempt in s["local_first"]["attempts"]:
            for d in attempt["documents"]:
                for why in d["escalated_because"]:
                    escalations[why] = escalations.get(why, 0) + 1
    card = Card(
        name="local_first_reading", title="Local reading first, the LLM last", kind="reading order",
        status="live" if all_same else "off",
        purpose="Reads each document with local readers first (text layer, label reader, OCR) and asks the LLM "
                "only when check digits, the form, the title or the image quality don't back the reading up.",
        allowed_to="Choose which reader's values the checks see. A reading that would fail or flag a check is "
                   "always re-read by the LLM first, so a local misread can never block a vendor.",
        trained_on=f"Not trained: rules. Proven on {len(report['scenarios'])} sample scenarios "
                   f"({report['runs']} runs) against the LLM's recorded readings of the same documents.",
        metrics={"scenarios_identical": f"{report['identical']} of {len(report['scenarios'])}",
                 "documents_read_locally": f"{report['read_locally']} of {report['documents']}",
                 "llm_calls_saved": report["llm_calls_saved"],
                 "why_the_llm_was_asked": dict(sorted(escalations.items(), key=lambda kv: -kv[1]))},
        params={"bar": "every scenario identical in decision and check rows"},
        trained_at=datetime.date.today().isoformat(),
    )
    save_card(card)
    print(f"{report['identical']}/{len(report['scenarios'])} scenarios identical; "
          f"{report['read_locally']}/{report['documents']} documents read without the LLM -> {card.status}")


if __name__ == "__main__":
    main()
