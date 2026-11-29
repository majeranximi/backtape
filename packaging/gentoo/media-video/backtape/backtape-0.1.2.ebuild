# Copyright 2026 majeranximi
# Distributed under the terms of the GNU General Public License v3

EAPI=8

PYTHON_COMPAT=( python3_{11..14} )

inherit python-single-r1 systemd xdg

DESCRIPTION="Replay buffer clipper for Linux gamers"
HOMEPAGE="https://github.com/majeranximi/backtape"
SRC_URI="https://github.com/majeranximi/backtape/archive/v${PV}.tar.gz -> ${P}.tar.gz"

LICENSE="GPL-3"
SLOT="0"
KEYWORDS="~amd64"
REQUIRED_USE="${PYTHON_REQUIRED_USE}"

# media-video/gpu-screen-recorder comes from the GURU overlay
RDEPEND="
	${PYTHON_DEPS}
	$(python_gen_cond_dep 'dev-python/pygobject:3[${PYTHON_USEDEP}]')
	gui-libs/gtk:4[introspection]
	gui-libs/libadwaita[introspection]
	media-libs/libpulse
	media-video/ffmpeg
	media-video/gpu-screen-recorder
	media-video/mpv[libmpv]
	x11-libs/libnotify
"

src_compile() { :; }

src_test() {
	emake PYTHON="${EPYTHON}" test
}

src_install() {
	emake DESTDIR="${D}" PREFIX="${EPREFIX}/usr" PYTHON="${EPYTHON}" \
		SYSTEMD_USER_DIR="$(systemd_get_userunitdir)" install
	einstalldocs
}
