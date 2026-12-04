"""Common entry point for the windowed and console Windows executables."""
from contextlib import redirect_stderr
from ctypes import windll
from io import StringIO
from os import devnull
import sys

from sielent.__main__ import main


if __name__ == "__main__":
    if sys.stderr is not None:
        raise SystemExit(main())
    # The GUI bootloader has no inherited console. Make a launch failure
    # visible on double click while leaving CLI stdout/stderr untouched.
    sys.stdout = open(devnull, "w", encoding="utf-8")
    error_text = StringIO()
    with redirect_stderr(error_text):
        try:
            result = main()
        except Exception as exc:
            result = 1
            print(str(exc), file=sys.stderr)
    if result:
        windll.user32.MessageBoxW(None, error_text.getvalue() or "SIELENT could not start.",
                                 "SIELENT BROWSER", 0x10)
    raise SystemExit(result)
