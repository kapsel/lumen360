import sys


def main() -> int:
    if "--viewer" in sys.argv[1:]:          # how a packaged app starts its viewer windows
        from .ui.viewer import main as viewer_main
        return viewer_main([a for a in sys.argv if a != "--viewer"])
    from .ui.app import run
    return run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
