"""Model Gateway (I-3): the only route to the model. One document per call, no tools (AI-1, AI-2).
Each call is logged with model and prompt versions. 60 s per call, two retries; after that the
caller marks the document "extraction failed"."""
from intake import audit, config


class ModelError(Exception):
    """Raised by a model adapter for a failed call (network error, refusal)."""


class MalformedOutput(Exception):
    """Raised by the parse function when the output breaks the contract (AI-3)."""


class ExtractionFailed(Exception):
    def __init__(self, reasons):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


class Gateway:
    def __init__(self, model, timeout=60, retries=2):
        self.model, self.timeout, self.retries = model, timeout, retries

    def extract(self, conn, document_id, pages, parse):
        """Send one document's pages; return parse(output). parse raises MalformedOutput."""
        prompt_version, prompt = config.current(conn, "extraction_prompt")
        request = {"document_id": document_id, "pages": list(pages)}   # nothing else leaves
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
                audit.record(conn, "system:intake", "model.call", target=document_id, after={
                    "model": self.model.name, "model_version": self.model.version,
                    "prompt_version": prompt_version, "attempt": attempt, "outcome": outcome})
            if outcome == "ok":
                return result
            reasons.append(outcome)
        raise ExtractionFailed(reasons)
