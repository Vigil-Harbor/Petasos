"""Windows wait failures do not supply an exit status for a live process."""

from typing import Any

import pytest

from petasos.scanners.semgrep.process import _WindowsChild


@pytest.mark.parametrize("wait", [0, 258, 0xFFFFFFFF, 0x80])
def test_windows_poll_requires_a_signaled_process(wait: int) -> None:
    class Kernel:
        @staticmethod
        def WaitForSingleObject(handle: Any, milliseconds: int) -> int:  # noqa: N802
            return wait

        @staticmethod
        def GetExitCodeProcess(handle: Any, reference: Any) -> int:  # noqa: N802
            reference._obj.value = 259
            return 1

    child = _WindowsChild.__new__(_WindowsChild)
    child.k = Kernel()
    child._process = object()
    if wait == 258:
        assert child.poll() is None
    elif wait == 0:
        assert child.poll() == 259
    else:
        with pytest.raises(OSError, match="semgrep.process_api_failure"):
            child.poll()
