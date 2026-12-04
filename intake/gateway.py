"""Model Gateway (I-3): the only route to the model. One document or one item list per call, no
tools (AI-1, AI-2). Each call is logged with model and prompt versions. 60 s per call, two retries;
after that the caller marks the document "extraction failed" or leaves the draft to the assistant."""
import os

from intake import audit, config


class ModelError(Exception):
    """Raised by a model adapter for a failed call (network error, refusal)."""


class MalformedOutput(Exception):
    """Raised by the parse function when the output breaks the contract (AI-3)."""


class ExtractionFailed(Exception):
    def __init__(self, reasons):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


def _text(output):
    if not isinstance(output, str) or not output.strip():
        raise MalformedOutput("empty draft")
    return output.strip()


class Gateway:
    def __init__(self, model, timeout=60, retries=2):
        self.model, self.timeout, self.retries = model, timeout, retries

    def extract(self, conn, document_id, pages, parse):
        """Send one document's pages; return parse(output). parse raises MalformedOutput."""
        request = {"document_id": document_id, "pages": list(pages)}   # nothing else leaves
        return self._call(conn, "extraction_prompt", request, parse, target=document_id)

    def draft(self, conn, case_id, first_name, items, problems=None):
        """Ask for a follow-up text. The model gets the first name and the open items, never a
        document (AI-1). problems: what R-9 found in the previous draft, on the one regeneration."""
        request = {"first_name": first_name, "items": list(items)}
        if problems:
            request["problems"] = list(problems)
        return self._call(conn, "draft_prompt", request, _text, target=case_id, case_id=case_id,
                          logged={"request": request})

    def _call(self, conn, prompt_key, request, parse, target, case_id=None, logged=None):
        prompt_version, prompt = config.current(conn, prompt_key)
        reasons = []
        for attempt in range(1, self.retries + 2):
            outcome = "ok"
            try:
                result = parse(self.model.complete(prompt, request, self.timeout))
            except TimeoutError:
                outcome = "timeout"
            except ModelError as e:
                outcome = f"model error: {e}"
            except MalformedOutput as e:
                outcome = f"malformed output: {e}"
            with conn:
                audit.record(conn, "system:intake", "model.call", target=target, case_id=case_id, after={
                    "prompt": prompt_key, "model": self.model.name, "model_version": self.model.version,
                    "prompt_version": prompt_version, "attempt": attempt, "outcome": outcome,
                    **(logged or {})})
            if outcome == "ok":
                return result
            reasons.append(outcome)
        raise ExtractionFailed(reasons)


def default_model():
    """The fake model unless INTAKE_MODEL=gemini. Tests always pass their own model."""
    if os.environ.get("INTAKE_MODEL", "fake") == "gemini":
        from intake.gemini_model import GeminiModel
        return GeminiModel()
    from intake.fake_model import FakeModel
    return FakeModel()
