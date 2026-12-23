"""Entry point for the single-file Windows build."""
from pathlib import Path
import sys
import os


def main():
    install = Path(sys.executable if getattr(sys,"frozen",False) else __file__).resolve().parent
    os.environ.setdefault("PAPER_DATA", str(install / "local"))
    if "--agent" in sys.argv:
        sys.argv.remove("--agent")
        import bridge
        bridge.INBOX = Path(os.environ["PAPER_DATA"]) / "bridge"
        bridge.serve()
    else:
        from native_main import run
        return run()


if __name__ == "__main__":
    sys.exit(main())
