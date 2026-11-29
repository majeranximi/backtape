"""CI: zainstalowana paczka ładuje całe GUI (GTK 4 + libadwaita) i usługę bez ekranu."""
import sys

sys.path.insert(0, "/usr/share/backtape")
import backtape.daemon  # noqa: E402,F401
import backtape.gui  # noqa: E402,F401

assert backtape.gui.__file__.startswith("/usr/share/backtape/"), backtape.gui.__file__
print("import ok:", backtape.gui.__file__)
