"""Document classification with lazy, revision-pinned ProsusAI/finbert."""

import math
from typing import Protocol

from pydantic import Field, model_validator

from ztrade.contracts import Model


class Probabilities(Model):
    positive: float = Field(ge=0, le=1)
    negative: float = Field(ge=0, le=1)
    neutral: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def valid_distribution(self):
        if not math.isclose(sum(self.model_dump().values()), 1, abs_tol=1e-5):
            raise ValueError("scores must form a probability distribution")
        return self


class Classifier(Protocol):
    model_revision: str
    tokenizer_revision: str
    policy: str

    def analyze(self, text: str) -> Probabilities: ...


class FinBERTAnalyzer:
    MODEL_NAME = "ProsusAI/finbert"
    REVISION = "0bc2ac10dda6929bcb1f77ccc43c7ec5c424f031"
    model_revision = f"{MODEL_NAME}@{REVISION}"
    tokenizer_revision = model_revision
    policy = "headline-summary-whitespace-v1:first-512-wordpieces"

    def __init__(self):
        self.model = None
        self.tokenizer = None

    def _load_model(self):
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.tokenizer = AutoTokenizer.from_pretrained(self.MODEL_NAME, revision=self.REVISION)
        self.model = AutoModelForSequenceClassification.from_pretrained(
            self.MODEL_NAME, revision=self.REVISION
        ).eval()

    def analyze(self, text: str) -> Probabilities:
        if not text.strip():
            raise ValueError("empty classifier input")
        if self.model is None:
            self._load_model()
        import torch

        tokens = self.tokenizer(text, return_tensors="pt", truncation=True, max_length=512)
        with torch.inference_mode():
            probs = torch.softmax(self.model(**tokens).logits[0], dim=-1).tolist()
        return Probabilities.model_validate(
            {self.model.config.id2label[i].lower(): p for i, p in enumerate(probs)}
        )


class FixtureClassifier:
    """Deterministic synthetic labels keyed by normalized headline; no model inference."""

    model_revision = "synthetic-fixture-v1"
    tokenizer_revision = "none"
    policy = "synthetic-headline-lookup-v1"

    def __init__(self, labels: dict[str, str]):
        self.labels = dict(labels)
        if set(labels.values()) - {"negative", "neutral", "positive"}:
            raise ValueError("unsupported fixture label")

    def analyze(self, text: str) -> Probabilities:
        label = self.labels[text.splitlines()[0]]
        return Probabilities(**{k: float(k == label) for k in Probabilities.model_fields})
