#!/bin/sh
# shiftmule yard census — one POSIX sh script. It reads, prints key=value lines
# and exits. Nothing is written on the host and nothing is installed.
#
# Run it by hand to see exactly what ShiftMule would learn:   sh census.sh
#
# Rules this file keeps (it has to run under dash, busybox ash, ksh93 and ksh):
#   no [[ ]], no arrays, no bash, no GNU-only flags, no sha256sum required.
# Unknown stays unknown. It does not guess.
#
# SM_ROOT is empty on a real machine. Tests set it so several fixture roots can
# share one kernel without pretending to be several kernels.

root=${SM_ROOT:-}

echo "census_version=1"
echo "hostname=$(uname -n 2>/dev/null)"
echo "kernel=$(uname -s 2>/dev/null)"
echo "kernel_rel=$(uname -r 2>/dev/null)"
# SunOS answers `uname -m` with the hardware class (i86pc). The instruction set
# an operator means by "x86_64" is what isainfo prints there (amd64, sparcv9).
if [ -z "$root" ] && [ "$(uname -s 2>/dev/null)" = SunOS ] && command -v isainfo >/dev/null 2>&1; then
  echo "arch=$(isainfo -n 2>/dev/null)"
elif [ -z "$root" ] && [ "$(uname -s 2>/dev/null)" = AIX ]; then
  # On AIX `uname -m` is the machine's serial-like id (00F84C0C4C00), not an
  # architecture. `uname -p` is the processor: powerpc. From IBM's documentation;
  # no AIX system has run this line yet.
  echo "arch=$(uname -p 2>/dev/null)"
else
  echo "arch=$(uname -m 2>/dev/null)"
fi

# --- identity ---------------------------------------------------------------
os_id=unknown
os_version=unknown
os_like=
os_build=
if [ -r "$root/etc/os-release" ]; then
  os_id=$(sed -n 's/^ID=//p' "$root/etc/os-release" | head -n 1 | tr -d '"')
  os_version=$(sed -n 's/^VERSION_ID=//p' "$root/etc/os-release" | head -n 1 | tr -d '"')
  os_like=$(sed -n 's/^ID_LIKE=//p' "$root/etc/os-release" | head -n 1 | tr -d '"')
  # Solaris keeps its update level here (11.4.90.0.0.212.0). Absent elsewhere.
  os_build=$(sed -n 's/^BUILD_ID=//p' "$root/etc/os-release" | head -n 1 | tr -d '"')
elif [ -r "$root/etc/oracle-release" ]; then
  os_id=ol
  os_version=$(sed -n 's/.*release //p' "$root/etc/oracle-release" | awk 'NR==1 {print $1}')
elif command -v oslevel >/dev/null 2>&1; then
  os_id=aix
  os_version=$(oslevel -s 2>/dev/null)
else
  sys=$(uname -s 2>/dev/null)
  case $sys in
    SunOS)
      # No os-release: Solaris 11.3 and older. `uname -v` there is the release
      # (11.3); on other SunOS kernels it is a build string, so fall back.
      os_id=solaris
      os_version=$(uname -v 2>/dev/null)
      case $os_version in
        [0-9]*) ;;
        *) os_version=$(uname -r 2>/dev/null) ;;
      esac
      ;;
    AIX)
      os_id=aix
      os_version=$(uname -v 2>/dev/null).$(uname -r 2>/dev/null)
      ;;
    *)
      os_id=$(printf '%s' "$sys" | tr 'A-Z' 'a-z')
      os_version=$(uname -r 2>/dev/null)
      ;;
  esac
fi
echo "os_id=${os_id:-unknown}"
echo "os_version=${os_version:-unknown}"
echo "os_like=$os_like"
echo "os_build=$os_build"

# --- tools: present or not, by command -v, nothing more ---------------------
has() {
  if command -v "$1" >/dev/null 2>&1; then
    echo "has_$1=yes"
  else
    echo "has_$1=no"
  fi
}

for tool in rsync tar bash sudo python3 \
            sha256sum sha256 digest openssl cksum \
            systemctl svcs svcadm lssrc startsrc rc-service service \
            dnf yum apt-get apk pkg installp; do
  has "$tool"
done

# --- ladders: the first tool that exists, in a fixed order ------------------
# On SunOS `digest` is in the core system and sha256sum arrives with an optional
# GNU package, so digest is asked first there. Everywhere else the order stands.
if [ -z "$root" ] && [ "$(uname -s 2>/dev/null)" = SunOS ] && command -v digest >/dev/null 2>&1; then
  echo "checksum_tool=digest"
elif command -v sha256sum >/dev/null 2>&1; then
  echo "checksum_tool=sha256sum"
elif command -v sha256 >/dev/null 2>&1; then
  echo "checksum_tool=sha256"
elif command -v digest >/dev/null 2>&1; then
  echo "checksum_tool=digest"
elif command -v cksum >/dev/null 2>&1; then
  echo "checksum_tool=cksum"
elif command -v openssl >/dev/null 2>&1; then
  echo "checksum_tool=openssl"
else
  echo "checksum_tool=none"
fi

if command -v systemctl >/dev/null 2>&1; then
  echo "service_tool=systemctl"
elif command -v svcs >/dev/null 2>&1; then
  echo "service_tool=svcs"
elif command -v lssrc >/dev/null 2>&1; then
  echo "service_tool=lssrc"
elif command -v rc-service >/dev/null 2>&1; then
  echo "service_tool=openrc"
elif command -v service >/dev/null 2>&1; then
  echo "service_tool=service"
else
  echo "service_tool=none"
fi

if command -v systemctl >/dev/null 2>&1; then
  echo "init=systemd"
elif command -v rc-service >/dev/null 2>&1; then
  echo "init=openrc"
elif command -v svcs >/dev/null 2>&1; then
  echo "init=smf"
elif command -v lssrc >/dev/null 2>&1; then
  echo "init=src"
else
  echo "init=unknown"
fi

if command -v dnf >/dev/null 2>&1; then
  echo "pkg=dnf"
elif command -v yum >/dev/null 2>&1; then
  echo "pkg=yum"
elif command -v apt-get >/dev/null 2>&1; then
  echo "pkg=apt"
elif command -v apk >/dev/null 2>&1; then
  echo "pkg=apk"
elif command -v installp >/dev/null 2>&1; then
  echo "pkg=installp"
elif command -v pkg >/dev/null 2>&1; then
  echo "pkg=pkg"
else
  echo "pkg=none"
fi

# --- capacity ---------------------------------------------------------------
# df -P keeps one line per filesystem, so a long device name cannot wrap.
dk=$(df -Pk "${root:-/}" 2>/dev/null | awk 'NR==2 {print $4}')
echo "disk_avail_kb=${dk:-unknown}"

if [ -r "$root/proc/cpuinfo" ]; then
  n=$(grep -c '^processor' "$root/proc/cpuinfo" 2>/dev/null)
  echo "nproc=${n:-unknown}"
elif [ -z "$root" ] && n=$(getconf NPROCESSORS_ONLN 2>/dev/null) && [ -n "$n" ]; then
  echo "nproc=$n"
elif [ -z "$root" ] && n=$(getconf _NPROCESSORS_ONLN 2>/dev/null) && [ -n "$n" ]; then
  echo "nproc=$n"
elif [ -z "$root" ] && command -v psrinfo >/dev/null 2>&1; then
  # Solaris 11.4 has no NPROCESSORS_ONLN in getconf. psrinfo: one line per CPU.
  n=$(psrinfo 2>/dev/null | grep -c on-line)
  echo "nproc=${n:-unknown}"
else
  echo "nproc=unknown"
fi

# --- things a Linux, Solaris or Power operator reads first ------------------
if [ -r "$root/etc/selinux/config" ]; then
  echo "selinux=$(sed -n 's/^SELINUX=//p' "$root/etc/selinux/config" | head -n 1)"
else
  echo "selinux="
fi

if [ -z "$root" ] && command -v zonename >/dev/null 2>&1; then
  echo "zone=$(zonename 2>/dev/null)"
elif [ -n "$root" ] && [ -r "$root/etc/zone" ]; then
  echo "zone=$(head -n 1 "$root/etc/zone")"
else
  echo "zone="
fi

# AIX: `uname -L` prints "<lpar number> <lpar name>".
if [ -z "$root" ] && [ "$(uname -s 2>/dev/null)" = AIX ]; then
  echo "lpar=$(uname -L 2>/dev/null | awk '{print $2}')"
elif [ -n "$root" ] && [ -r "$root/etc/lpar" ]; then
  echo "lpar=$(head -n 1 "$root/etc/lpar")"
else
  echo "lpar="
fi

# The control node works out clock skew from this; the host does not guess it.
echo "clock=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "census_end=1"
