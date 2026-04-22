"""Detector protocol + default HuggingFace wrapper around ``openai/privacy-filter``.

Loading the model is deferred to first use so unit tests can run without
pulling multi-GB weights. Consumers can swap in any callable returning a
list of ``Span`` dicts.
"""

from __future__ import annotations

from typing import Any, Protocol, TypedDict, runtime_checkable


class Span(TypedDict):
    label: str
    start: int
    end: int
    text: str


@runtime_checkable
class Detector(Protocol):
    def detect(self, text: str) -> list[Span]: ...


class HFDetector:
    """Thin wrapper over ``transformers.pipeline(task='token-classification', ...)``.

    Maps the pipeline's ``entity_group`` output onto Privacy Filter's label
    vocabulary. Labels outside the expected vocabulary are passed through;
    the ``Policy`` will route unknown labels to its default operator.
    """

    def __init__(
        self,
        model: str = "openai/privacy-filter",
        *,
        device: int | str | None = None,
        aggregation_strategy: str = "simple",
    ) -> None:
        self._model_name = model
        self._device = device
        self._aggregation_strategy = aggregation_strategy
        self._pipeline: Any | None = None

    def _ensure_pipeline(self) -> Any:
        if self._pipeline is not None:
            return self._pipeline
        try:
            from transformers import pipeline  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover
            raise ImportError(
                "HFDetector requires 'transformers' and 'torch'. "
                "Install with: pip install veilstream[ml]  (or install them directly)"
            ) from exc
        kwargs: dict[str, Any] = {
            "task": "token-classification",
            "model": self._model_name,
            "aggregation_strategy": self._aggregation_strategy,
        }
        if self._device is not None:
            kwargs["device"] = self._device
        self._pipeline = pipeline(**kwargs)
        return self._pipeline

    def detect(self, text: str) -> list[Span]:
        if not text:
            return []
        pipe = self._ensure_pipeline()
        raw = pipe(text)
        spans: list[Span] = []
        for item in raw:
            label = str(item.get("entity_group") or item.get("entity") or "").lower()
            start = int(item["start"])
            end = int(item["end"])
            spans.append(
                Span(label=label, start=start, end=end, text=text[start:end])
            )
        return spans


def load_default_detector(model: str = "openai/privacy-filter") -> HFDetector:
    return HFDetector(model=model)


__all__ = ["Detector", "HFDetector", "Span", "load_default_detector"]
