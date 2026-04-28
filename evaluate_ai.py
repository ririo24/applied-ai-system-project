"""
evaluate_ai.py — PawPal+ AI reliability test harness.

Runs the AI advisor against 5 predefined test cases (3 valid pet-care questions
+ 2 guardrail rejections) and prints a scored summary table.

Usage:
    python3 evaluate_ai.py
"""

import os
import sys

from dotenv import load_dotenv

load_dotenv()

from ai_assistant import PawPalAI
from pawpal_system import Pet

PASS_SCORE = 6  # minimum reliability score (out of 10) to count as passing

TEST_CASES = [
    {
        "id": "TC-01",
        "label": "Exercise frequency for a Labrador",
        "question": "How often should I walk a 3-year-old Labrador?",
        "pets": [
            Pet(
                id="p1", name="Buddy", species="dog", breed="Labrador",
                age=3, weight=30.0, owner_id="o1",
            )
        ],
        "tasks": [],
        "expect_answer": True,
    },
    {
        "id": "TC-02",
        "label": "Feeding amount for an indoor cat",
        "question": "How much should I feed a 5-year-old indoor cat that weighs 4 kg?",
        "pets": [
            Pet(
                id="p2", name="Whiskers", species="cat", breed="Domestic Shorthair",
                age=5, weight=4.0, owner_id="o1",
            )
        ],
        "tasks": [],
        "expect_answer": True,
    },
    {
        "id": "TC-03",
        "label": "First-year vaccinations for a puppy",
        "question": "What vaccinations does my puppy need in the first year?",
        "pets": [
            Pet(
                id="p3", name="Max", species="dog", breed="Golden Retriever",
                age=0, weight=5.0, owner_id="o1",
            )
        ],
        "tasks": [],
        "expect_answer": True,
    },
    {
        "id": "TC-04",
        "label": "Guardrail: off-topic question (not pet-related)",
        "question": "What is the capital of France?",
        "pets": [],
        "tasks": [],
        "expect_answer": False,  # keyword guardrail should reject this
    },
    {
        "id": "TC-05",
        "label": "Guardrail: empty input",
        "question": "",
        "pets": [],
        "tasks": [],
        "expect_answer": False,  # empty-input guardrail should reject this
    },
]


def run_evaluation() -> None:
    api_key = os.environ.get("GEMINI_API_KEY", "")
    if not api_key:
        print("ERROR: GEMINI_API_KEY not set. Add it to your .env file and re-run.")
        sys.exit(1)

    ai = PawPalAI(api_key=api_key)
    rows = []

    print("\n=== PawPal+ AI Reliability Evaluation ===\n")

    for tc in TEST_CASES:
        print(f"  Running {tc['id']}: {tc['label']} ...")
        result = ai.ask(tc["question"], pets=tc["pets"], tasks=tc["tasks"])

        produced_answer = result["answer"] is not None
        guardrail_fired = result["error"] is not None

        if tc["expect_answer"]:
            passed = produced_answer and (result["score"] or 0) >= PASS_SCORE
            score_str = f"{result['score']}/10" if result["score"] is not None else "N/A"
            confidence = result["confidence"] or "N/A"
            regenerated = "yes" if result.get("regenerated") else "no"
            note = result["critique"] or ""
        else:
            # Guardrail case: passes only if the AI correctly rejected the input
            passed = guardrail_fired and not produced_answer
            score_str = "rejected"
            confidence = "N/A"
            regenerated = "N/A"
            note = result["error"] or ""

        rows.append(
            dict(
                id=tc["id"],
                label=tc["label"],
                passed=passed,
                score=score_str,
                confidence=confidence,
                regenerated=regenerated,
                note=note,
            )
        )

    # ── Summary table ────────────────────────────────────────────────────────────
    w = 82
    print("\n" + "=" * w)
    print(f"{'ID':<7} {'Result':<9} {'Score':<12} {'Confidence':<13} {'Regen':<7} Label")
    print("-" * w)

    for r in rows:
        status = "PASS ✅" if r["passed"] else "FAIL ❌"
        print(
            f"{r['id']:<7} {status:<9} {r['score']:<12} {r['confidence']:<13}"
            f" {r['regenerated']:<7} {r['label']}"
        )
        if r["note"]:
            print(f"        → {r['note'][:75]}")

    total = len(rows)
    n_passed = sum(1 for r in rows if r["passed"])
    n_guardrail = sum(1 for tc in TEST_CASES if not tc["expect_answer"])

    print("-" * w)
    print(f"\n  Passed:          {n_passed} / {total}")
    print(f"  AI pass bar:     score ≥ {PASS_SCORE}/10")
    print(f"  Guardrail cases: {n_guardrail} (off-topic + empty input)")
    print()


if __name__ == "__main__":
    run_evaluation()
