"""Direct scanner construction validates the probability cutoff."""

import pytest

from petasos.scanners.prompt_guard import PromptGuardScanner


@pytest.mark.parametrize("threshold", [float("nan"), float("inf"), -float("inf"), -0.1, 1.1, 2.0])
def test_invalid_direct_cutoff_is_rejected(threshold: float) -> None:
    with pytest.raises(ValueError, match="threshold"):
        PromptGuardScanner(threshold=threshold)
