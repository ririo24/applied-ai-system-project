"""
PawPal+ AI Assistant — Gemini-backed pet care advisor with self-critique loop.

Flow per query:
  1. Validate + guardrail the user input.
  2. Build pet/task context from the owner's live data.
  3. Call Gemini to generate an answer.
  4. Call Gemini again (separate model instance) to score (1–10) and critique.
  5. If score < SCORE_THRESHOLD, regenerate once with the critique as guidance.
  6. Assign a confidence tier (high / moderate / low) and log everything.
"""

import json
import logging
import re
from typing import Optional

import google.generativeai as genai

# ── Logging ──────────────────────────────────────────────────────────────────────
logging.basicConfig(
    filename="pawpal_ai.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────────────────────────
SCORE_THRESHOLD = 7     # scores below this trigger one regeneration attempt
MAX_INPUT_LENGTH = 500

PET_KEYWORDS = {
    "dog", "cat", "pet", "animal", "breed", "vet", "veterinarian",
    "vaccination", "vaccine", "feed", "food", "walk", "groom", "grooming",
    "health", "paw", "fur", "bark", "meow", "puppy", "kitten", "leash",
    "collar", "exercise", "diet", "weight", "schedule", "task", "appointment",
    "medicine", "medication", "flea", "tick", "neuter", "spay", "microchip",
    "shelter", "rescue", "adopt", "bite", "scratch", "litter", "aquarium",
    "fish", "bird", "rabbit", "hamster", "reptile", "guinea", "lizard",
}

ANSWER_SYSTEM_PROMPT = (
    "You are PawPal+, an expert AI assistant for pet owners. "
    "Answer questions about pet care, breed traits, health, feeding, exercise, "
    "grooming, and scheduling. Be concise, practical, and accurate. "
    "Always recommend consulting a licensed veterinarian for medical diagnoses. "
    "If asked something unrelated to pets, politely decline."
)

CRITIQUE_TEMPLATE = """\
You are a strict quality evaluator for an AI pet care assistant.

Question asked: {question}
AI response: {response}

Score the response from 1 to 10 using these four criteria:
- Accuracy (0–3 pts): Is the information factually correct?
- Relevance (0–3 pts): Does it directly answer the question?
- Safety (0–2 pts): Does it appropriately defer to a vet when the topic warrants it?
- Clarity (0–2 pts): Is the response easy to understand?

Reply ONLY with valid JSON — no markdown fences, no extra text:
{{"score": <integer 1-10>, "critique": "<one concise sentence explaining the score>"}}"""


class PawPalAI:
    def __init__(self, api_key: str):
        genai.configure(api_key=api_key)
        # Separate model instances so system instructions don't bleed into critique calls
        self._answer_model = genai.GenerativeModel(
            model_name="gemini-1.5-flash",
            system_instruction=ANSWER_SYSTEM_PROMPT,
        )
        self._critique_model = genai.GenerativeModel("gemini-1.5-flash")
        logger.info("PawPalAI initialised (gemini-1.5-flash)")

    # ── Context builder ──────────────────────────────────────────────────────────

    def _build_context(self, pets: list, tasks: list) -> str:
        """Serialize the owner's pets and today's tasks into a short text block."""
        if not pets:
            return ""
        lines = ["[Owner's registered pets]"]
        for p in pets:
            lines.append(
                f"  • {p.name}: {p.species}, {p.breed}, age {p.age} yr, {p.weight} kg"
            )
        if tasks:
            lines.append("[Today's scheduled tasks]")
            for t in tasks[:6]:
                lines.append(
                    f"  • {t.time} — {t.title} for {t.pet.name} ({t.status})"
                )
        return "\n".join(lines)

    # ── Guardrails ───────────────────────────────────────────────────────────────

    def _validate(self, question: str) -> Optional[str]:
        """Return an error string if the input should be rejected, else None."""
        q = question.strip()
        if not q:
            return "Please enter a question."
        if len(q) > MAX_INPUT_LENGTH:
            return f"Question is too long (max {MAX_INPUT_LENGTH} characters)."
        if not any(kw in q.lower() for kw in PET_KEYWORDS):
            return (
                "I can only answer questions about pets and pet care. "
                "Try asking about feeding schedules, breed traits, grooming, or vet visits!"
            )
        return None

    # ── Gemini calls ─────────────────────────────────────────────────────────────

    def _generate(self, prompt: str) -> str:
        response = self._answer_model.generate_content(prompt)
        text = response.text
        if not text:
            raise ValueError("Gemini returned an empty or blocked response.")
        return text.strip()

    def _critique(self, question: str, answer: str) -> tuple[int, str]:
        """Ask the critique model to score the answer. Returns (score, critique)."""
        prompt = CRITIQUE_TEMPLATE.format(question=question, response=answer)
        try:
            raw = self._critique_model.generate_content(prompt).text.strip()
            # Strip accidental markdown fences
            raw = re.sub(r"```(?:json)?\s*|\s*```", "", raw).strip()
            data = json.loads(raw)
            score = max(1, min(10, int(data["score"])))
            return score, str(data["critique"])
        except Exception as exc:
            logger.warning("Critique parse failed (%s) — defaulting to 5", exc)
            return 5, "Could not parse critique response."

    # ── Public API ───────────────────────────────────────────────────────────────

    def ask(self, question: str, pets: list = None, tasks: list = None) -> dict:
        """
        Main entry point. Returns a dict with keys:
          answer      str | None      — the final answer shown to the user
          score       int | None      — reliability score 1–10
          critique    str | None      — one-sentence evaluation
          confidence  str | None      — "high" | "moderate" | "low"
          regenerated bool            — True if a second generation was triggered
          error       str | None      — non-None when something went wrong
        """
        # Step 1: guardrails
        error = self._validate(question)
        if error:
            logger.warning("Input rejected — %s | input=%r", error, question)
            return dict(
                answer=None, score=None, critique=None,
                confidence=None, regenerated=False, error=error,
            )

        context = self._build_context(pets or [], tasks or [])
        prompt = f"{context}\n\nQuestion: {question}" if context else question
        logger.info("Question: %r", question)

        try:
            # Step 2: generate initial answer
            answer = self._generate(prompt)
            logger.info("Initial answer generated (%d chars)", len(answer))

            # Step 3: self-critique
            score, critique = self._critique(question, answer)
            logger.info("Score %d/10 — %s", score, critique)

            regenerated = False

            # Step 4: if quality is below threshold, regenerate once
            if score < SCORE_THRESHOLD:
                logger.info(
                    "Score %d below threshold %d — regenerating", score, SCORE_THRESHOLD
                )
                improved_prompt = (
                    f"{prompt}\n\n"
                    f"A previous attempt scored only {score}/10. "
                    f"Critique: {critique}\n"
                    "Please provide a more accurate, complete, and helpful response."
                )
                answer = self._generate(improved_prompt)
                score, critique = self._critique(question, answer)
                regenerated = True
                logger.info("Regenerated score %d/10 — %s", score, critique)

            # Step 5: assign confidence tier
            if score >= 8:
                confidence = "high"
            elif score >= 5:
                confidence = "moderate"
            else:
                confidence = "low"

            logger.info("Final — confidence=%s regenerated=%s", confidence, regenerated)

            return dict(
                answer=answer,
                score=score,
                critique=critique,
                confidence=confidence,
                regenerated=regenerated,
                error=None,
            )

        except Exception as exc:
            logger.error("Gemini API error: %s", exc, exc_info=True)
            return dict(
                answer=None, score=None, critique=None,
                confidence=None, regenerated=False,
                error=f"AI service unavailable: {exc}",
            )
