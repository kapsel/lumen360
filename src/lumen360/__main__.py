import multiprocessing
import sys


def main() -> int:
    multiprocessing.freeze_support()        # exports run in a spawned child process
    args = sys.argv[1:]
    if "--viewer" in args:                  # how a packaged app starts its viewer windows
        from .ui.viewer import main as viewer_main
        return viewer_main([a for a in sys.argv if a != "--viewer"])
    if "--version" in args:
        from . import __version__
        print(f"Lumen360 {__version__}")
        return 0
    if "--self-test" in args:
        from .selftest import run as self_test
        return self_test()
    from .ui.app import run
    return run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
