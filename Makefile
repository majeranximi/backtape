# make install [PREFIX=/usr/local] [DESTDIR=] [SYSTEMD_USER_DIR=] [PYTHON=python3]
PREFIX ?= /usr/local
BINDIR ?= $(PREFIX)/bin
DATADIR ?= $(PREFIX)/share
APPDIR ?= $(DATADIR)/backtape
SYSTEMD_USER_DIR ?= $(PREFIX)/lib/systemd/user
PYTHON ?= python3
SUBST = sed -e 's|@BINDIR@|$(BINDIR)|g' -e 's|@APPDIR@|$(APPDIR)|g' -e 's|@PYTHON@|$(PYTHON)|g'

all:

test:
	$(PYTHON) tests_i18n.py

install:
	install -d $(DESTDIR)$(APPDIR)/backtape
	install -m644 backtape/*.py $(DESTDIR)$(APPDIR)/backtape/
	install -d $(DESTDIR)$(BINDIR) $(DESTDIR)$(DATADIR)/applications \
		$(DESTDIR)$(DATADIR)/icons/hicolor/scalable/apps $(DESTDIR)$(SYSTEMD_USER_DIR)
	$(SUBST) data/backtape.in > $(DESTDIR)$(BINDIR)/backtape
	chmod 755 $(DESTDIR)$(BINDIR)/backtape
	$(SUBST) data/backtape.desktop.in > $(DESTDIR)$(DATADIR)/applications/backtape.desktop
	$(SUBST) data/backtape.service.in > $(DESTDIR)$(SYSTEMD_USER_DIR)/backtape.service
	install -m644 data/backtape.svg $(DESTDIR)$(DATADIR)/icons/hicolor/scalable/apps/backtape.svg

uninstall:
	rm -rf $(DESTDIR)$(APPDIR)
	rm -f $(DESTDIR)$(BINDIR)/backtape $(DESTDIR)$(DATADIR)/applications/backtape.desktop \
		$(DESTDIR)$(DATADIR)/icons/hicolor/scalable/apps/backtape.svg $(DESTDIR)$(SYSTEMD_USER_DIR)/backtape.service

.PHONY: all test install uninstall
