"""Offline response-grounding evaluation."""

__all__ = ["evaluate_cases", "load_cases"]


def __getattr__(name):
    if name in __all__:
        from . import evaluator

        return getattr(evaluator, name)
    raise AttributeError(name)
