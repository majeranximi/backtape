"""backtape [gui|daemon|save|status|reload]"""
import sys


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "gui"
    if cmd == "daemon":
        from .daemon import main as run
        run()
    elif cmd in ("save", "status", "reload", "quit"):
        from .control import main as run
        run()
    else:
        if cmd == "gui":
            sys.argv = [sys.argv[0]] + sys.argv[2:]
        from .gui import main as run
        run()


if __name__ == "__main__":
    main()
