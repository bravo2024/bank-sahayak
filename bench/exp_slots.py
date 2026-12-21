"""Slot / numeral parser evaluation: a typed table of action-driving slots.

Slots are what actually move money-adjacent state: the customer ID, the card
last-4, the amount (Indian numbering: lakh, crore, dedh, sava, paune), the
transaction ordinal and the callback time slot. Every case is a pure function
call (no API, no network).

Writes artifacts/slots.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from bank import slots

ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts"

AMOUNT_CASES = [
    ("12,000", 12000), ("1,20,000", 120000), ("₹12,000", 12000), ("12000", 12000),
    ("500", 500), ("1,250", 1250), ("9,99,999", 999999), ("75,000", 75000),
    ("12k", 12000), ("50k", 50000), ("2.5 lakh", 250000), ("1.5 lakh", 150000),
    ("10 lakh", 1000000), ("2.5 crore", 25000000), ("12 hazar", 12000),
    ("barah hazaar", 12000), ("gyarah hazaar do sau", 11200), ("dedh lakh", 150000),
    ("dedh sau", 150), ("dedh crore", 15000000), ("sava do lakh", 225000),
    ("sava teen lakh", 325000), ("paune teen lakh", 275000), ("paune do lakh", 175000),
    ("dhai lakh", 250000), ("adha lakh", 50000), ("pachpan hazaar", 55000),
    ("do lakh pachas hazaar", 250000), ("ek lakh", 100000), ("sau rupaye", 100),
    ("sattar hazaar", 70000), ("nabbe hazaar", 90000), ("twenty thousand", 20000),
    ("fifty five thousand", 55000), ("one lakh twenty thousand", 120000),
    ("two crore", 20000000), ("डेढ़ लाख", 150000), ("पचपन हज़ार", 55000),
    ("दो लाख", 200000), ("पाँच सौ", 500), ("no amount here", None),
]

ID_CASES = [
    ("55501234567", "55501234567"), ("५५५०१२३४५६७", "55501234567"),
    ("555 0123 4567", "55501234567"),
    ("five five five zero one two three four five six seven", "55501234567"),
    ("customer id 55509876543", "55509876543"), ("id 55502468135", "55502468135"),
    ("55501234567 pe call", "55501234567"), ("no id 12345", None),
    ("कस्टमर आईडी फ़ाइव फ़ाइव फ़ाइव ज़ीरो वन टू थ्री फ़ोर फ़ाइव सिक्स सेवन", "55501234567"),
]

LAST4_CASES = [
    ("4821", "4821"), ("last four 4821", "4821"), ("last 4 digits 7310", "7310"),
    ("ending 1904", "1904"), ("char aath do ek", "4821"), ("four eight two one", "4821"),
    ("4821 pe block", "4821"), ("no digits here", None),
    ("लास्ट फ़ोर फ़ोर एट टू वन", "4821"),
    ("last four four eight two one", "4821"),
    ("आखिरी चार चार आठ दो एक", "4821"),
    ("கடைசி நான்கு நான்கு எட்டு இரண்டு ஒன்று", "4821"),
]

ORDINAL_CASES = [
    ("pehla transaction", 1), ("doosra wala", 2), ("third one", 3), ("पहला", 1),
    ("the second one", 2), ("none", None),
]

CALLBACK_CASES = [
    ("morning", "morning"), ("subah call karo", "morning"), ("शाम को कॉल", "evening"),
    ("afternoon", "afternoon"), ("दोपहर में", "afternoon"), ("evening please", "evening"),
    ("whenever", None), ("morning", "morning"),
]

SPECS = [
    ("amount_paise", lambda t: slots.extract_amount_paise(t),
     [(t, None if r is None else r * 100) for t, r in AMOUNT_CASES]),
    ("customer_id", slots.extract_customer_id, ID_CASES),
    ("last4", slots.extract_last4, LAST4_CASES),
    ("ordinal", slots.extract_ordinal, ORDINAL_CASES),
    ("callback_slot", slots.extract_callback_slot, CALLBACK_CASES),
]


def main() -> int:
    by_slot: dict[str, dict] = {}
    failures: list[dict] = []
    all_rows: list[dict] = []
    for name, fn, cases in SPECS:
        ok = 0
        for text, expected in cases:
            got = fn(text)
            passed = got == expected
            ok += int(passed)
            row = {"slot": name, "text": text, "expected": expected, "got": got, "passed": passed}
            all_rows.append(row)
            if not passed:
                failures.append(row)
        by_slot[name] = {"n": len(cases), "correct": ok, "accuracy": ok / len(cases)}
    total = sum(v["n"] for v in by_slot.values())
    correct = sum(v["correct"] for v in by_slot.values())
    out = {
        "note": "Pure-function parser evaluation on typed text. No ASR involved; "
                "voiced slot accuracy is a separate, credit-blocked experiment.",
        "total_cases": total,
        "correct": correct,
        "accuracy": correct / total,
        "by_slot": by_slot,
        "failures": failures,
        "cases": all_rows,
    }
    ARTIFACTS.mkdir(exist_ok=True)
    (ARTIFACTS / "slots.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    for k, v in by_slot.items():
        print(f"{k:14s} {v['correct']}/{v['n']} = {v['accuracy']:.3f}")
    print(f"overall {correct}/{total} = {correct / total:.3f}")
    for f in failures:
        print("FAIL", f)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
