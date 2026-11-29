Name:           backtape
Version:        0.1.2
Release:        1%{?dist}
Summary:        Replay buffer clipper for Linux gamers
License:        GPL-3.0-only
URL:            https://github.com/majeranximi/backtape
Source0:        %{url}/archive/v%{version}/%{name}-%{version}.tar.gz
BuildArch:      noarch
BuildRequires:  make
BuildRequires:  python3
BuildRequires:  systemd-rpm-macros
Requires:       python3
Requires:       python3-gobject
Requires:       gtk4
Requires:       libadwaita
Requires:       mpv-libs
# ffmpeg-free works for recording; RPM Fusion's ffmpeg adds H.264 for exports
Requires:       /usr/bin/ffmpeg
Requires:       pulseaudio-utils
Requires:       libnotify
# from COPR: dnf copr enable brycensranch/gpu-screen-recorder-git
Requires:       gpu-screen-recorder

%description
Keeps the last minutes of gameplay in memory and saves them as a clip with a
global hotkey. Includes a gallery, a trimming editor and separate audio tracks
that can be muted or rebalanced before export.

%prep
%autosetup

%build

%check
make test

%install
%make_install PREFIX=%{_prefix} SYSTEMD_USER_DIR=%{_userunitdir}

%files
%license LICENSE
%doc README.md
%{_bindir}/backtape
%{_datadir}/backtape/
%{_datadir}/applications/backtape.desktop
%{_datadir}/icons/hicolor/scalable/apps/backtape.svg
%{_userunitdir}/backtape.service

%changelog
* Sun Nov 29 2026 majeranximi <351011392+majeranximi@users.noreply.github.com> - 0.1.2-1
- Work without systemd (OpenRC, runit, s6) via XDG autostart; Gentoo overlay fixes

* Sun Nov 29 2026 majeranximi <351011392+majeranximi@users.noreply.github.com> - 0.1.1-1
- install.sh installs missing dependencies and builds gpu-screen-recorder where it is not packaged

* Sun Nov 29 2026 majeranximi <351011392+majeranximi@users.noreply.github.com> - 0.1.0-1
- Initial release
