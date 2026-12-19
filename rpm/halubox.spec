Name:           halubox
Version:        1.1.0
Release:        1%{?dist}
Summary:        Simple KVM Web-Based Manager

License:        MIT
URL:            https://planetkode.com
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch

BuildRequires:  systemd-rpm-macros
Requires:       python3 >= 3.9
Requires:       python3-pip
Requires:       python3-libvirt
Requires:       python3-psutil
Requires:       libvirt-daemon-kvm
Requires:       libvirt-client
Requires:       qemu-img
Requires:       systemd
Recommends:     qemu-kvm
Recommends:     edk2-ovmf
Recommends:     swtpm
Recommends:     swtpm-tools
Recommends:     novnc

%description
HaluBox is a Simple KVM Web-Based Manager for KVM/QEMU hypervisors powered
by libvirt.

Features include:
- Embedded VNC graphical console (noVNC) and Serial TTY console via native
  WebSocket proxies without requiring an external websockify daemon
- Full VM lifecycle management and creation wizard (Linux, Windows 10/11
  with UEFI/Secure Boot/TPM 2.0/Hyper-V, and OS X x86/ARM64 QEMU TCG)
- CPU topology/mode, memory ballooning/hugepages, storage disks/ISO/pools,
  and virtual network/bridge management
- Import .ova virtual machines (VirtualBox/VMware) with automatic VMDK->QCOW2
- VM snapshot management (create, revert, delete)
- Direct browser ISO upload with real-time progress
- Multi-node Cluster management & VM migration (qemu+ssh)
- JWT authentication and role-based user management (admin/operator/viewer)

%prep
%autosetup -n %{name}-%{version}

%build
# Pure Python + static web assets; no compile step required.

%install
rm -rf %{buildroot}

install -d -m 0755 %{buildroot}%{_datadir}/%{name}
cp -a backend static requirements.txt %{buildroot}%{_datadir}/%{name}/

install -d -m 0755 %{buildroot}%{_bindir}
install -m 0755 bin/halubox %{buildroot}%{_bindir}/halubox

install -d -m 0755 %{buildroot}%{_sysconfdir}/sysconfig
install -m 0644 packaging/halubox.default %{buildroot}%{_sysconfdir}/sysconfig/halubox

install -d -m 0755 %{buildroot}%{_unitdir}
install -m 0644 rpm/halubox.service %{buildroot}%{_unitdir}/halubox.service

install -d -m 0755 %{buildroot}%{_mandir}/man1
install -m 0644 man/halubox.1 %{buildroot}%{_mandir}/man1/halubox.1

install -d -m 0750 %{buildroot}%{_sharedstatedir}/%{name}

%post
mkdir -p %{_sharedstatedir}/%{name}
chmod 0750 %{_sharedstatedir}/%{name}

# Pastikan fastapi/uvicorn/python-multipart tersedia (Rocky/AlmaLinux 9 tidak selalu menyertakannya di repo BaseOS)
if ! python3 -c "import fastapi, uvicorn, multipart" >/dev/null 2>&1; then
  if [ ! -x "%{_datadir}/%{name}/.venv/bin/python3" ]; then
    python3 -m venv --system-site-packages "%{_datadir}/%{name}/.venv" >/dev/null 2>&1 || true
  fi
  if [ -x "%{_datadir}/%{name}/.venv/bin/pip" ]; then
    "%{_datadir}/%{name}/.venv/bin/pip" install --quiet --no-input \
      "fastapi>=0.115.0" "uvicorn[standard]>=0.30.0" "pydantic>=2.8.0" "python-multipart>=0.0.9" \
      >/dev/null 2>&1 || true
  fi
fi

%systemd_post halubox.service
if [ -d /run/systemd/system ]; then
  systemctl enable --now libvirtd.socket >/dev/null 2>&1 || true
  systemctl enable --now libvirtd.service >/dev/null 2>&1 || true
  systemctl enable --now halubox.service >/dev/null 2>&1 || true
fi

%preun
%systemd_preun halubox.service

%postun
%systemd_postun_with_restart halubox.service
if [ "$1" -eq 0 ]; then
  rm -rf "%{_datadir}/%{name}/.venv" >/dev/null 2>&1 || true
fi

%files
%license LICENSE
%doc README.md
%{_bindir}/halubox
%{_datadir}/%{name}/
%config(noreplace) %{_sysconfdir}/sysconfig/halubox
%{_unitdir}/halubox.service
%{_mandir}/man1/halubox.1*
%dir %attr(0750,root,root) %{_sharedstatedir}/%{name}

%changelog
* Thu Dec 17 2026 PlanetKode <wagungs@gmail.com> - 1.1.0-1
- Initial RPM release of HaluBox (Simple KVM Web-Based Manager) for Rocky Linux,
  AlmaLinux, RHEL 9, and Fedora.
- Includes embedded VNC (noVNC) and Serial web console, Windows 10/11 & OS X
  x86/ARM QEMU TCG presets, .ova import, snapshots, browser ISO upload,
  multi-node cluster & VM migration, and JWT user management.
