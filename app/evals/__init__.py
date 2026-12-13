"""Offline evals of Claude's output: fit scores against C's own labels, form answers against a labeled form set."""


class EvalError(Exception):
    """Something C has to do before the eval can run."""
