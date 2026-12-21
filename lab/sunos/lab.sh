#!/usr/bin/env bash
# sunos — a virtual-machine lab for ShiftMule on Solaris 11.4 and illumos.
#
#   ./lab.sh up        boot the machines under QEMU, make the login user, pin host keys
#   ./lab.sh env       print the exports that point `shiftmule` at the lab
#   ./lab.sh sm ...    run shiftmule against the lab (e.g. ./lab.sh sm yard census)
#   ./lab.sh drift H   change two things by hand on host H, to be found by --assess
#   ./lab.sh shell H   a shell on host H, as the lab's login user
#   ./lab.sh status    what is running
#   ./lab.sh check     the whole walkthrough, unattended, with assertions (CI runs this)
#   ./lab.sh adopt NAME KIND ALIAS   use a machine that is already running (CI does this)
#   ./lab.sh down      stop the machines (add --disks to throw their disks away too)
#
# A container cannot run a SunOS kernel, so this lab boots real ones:
#
#   omni01     OmniOS r151060 (illumos), from downloads.omnios.org. Always.
#   sol114     Oracle Solaris 11.4, global zone.            Only if you say so:
#   sol114z1   Oracle Solaris 11.4, non-global zone z1.     see README.md.
#
# Solaris is Oracle's software under Oracle's licence. The lab downloads it only
# when LAB_SOLARIS=accept is set, or uses your own image (LAB_SOLARIS_IMAGE).
#
# Needs qemu-system-x86_64 with KVM, curl, zstd, ssh, and one of genisoimage,
# mkisofs or xorriso. Nothing outside this directory is written, and the lab's
# ssh reads only its own known_hosts. Everything listens on 127.0.0.1.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
work="$here/.work"
images="${LAB_IMAGE_DIR:-$work/images}"
login="mule"

OMNIOS_URL="https://downloads.omnios.org/media/stable/omnios-r151060.cloud.qcow2"
OMNIOS_SHA="fbc636747d3e099d2c226c56648a0eabebbc7f1540a8ec9c99b67ceeb6f9b4c1"
# Oracle Solaris 11.4.90 CBE, installed unattended from Oracle's text installer
# by the anyvm-org/solaris-builder project (the image vmactions/solaris-vm boots).
SOLARIS_URL="https://github.com/anyvm-org/solaris-builder/releases/download/v2.0.8"
SOLARIS_SHA="57c9454d4f6d9a12a5be69f6b62f44975a9fdfe8fbbb3c0d3a4d02e0b91cdb5a"   # of the unpacked qcow2
OMNIOS_PORT=2211
SOLARIS_PORT=2212
ZONE_PORT=2213
ZONE_NAME=z1
# QEMU's user network. The prebuilt Solaris image takes .254 by DHCP; the zone
# shares the global zone's stack and is given .253.
NET=192.168.122
state="$work/hosts.tsv"    # name | kind | address | port | zone ("-" or its name) | root ssh command

die() { echo "sunos: $*" >&2; exit 1; }
say() { echo "sunos: $*"; }

lab_env() {
  cat <<ENV
export PATH="$work/bin:$repo/bin:\$PATH"
export SHIFTMULE_INVENTORY="$work/inventory.yml"
cd "$here" && mkdir -p .shiftmule
ENV
}

want_solaris() { [ "${LAB_SOLARIS:-}" = accept ] || [ -n "${LAB_SOLARIS_IMAGE:-}" ] || [ -f "$images/solaris-11.4.qcow2" ]; }
want_zone() { [ "${LAB_ZONE:-yes}" != no ]; }

prepare() {
  # .shiftmule makes this directory a project, so the lab's run records, census
  # and ledger stay here instead of in your per-user state.
  mkdir -p "$work/bin" "$images" "$here/.shiftmule"
  chmod 700 "$work"
  [ -f "$work/id_ed25519" ] || ssh-keygen -q -t ed25519 -N "" -C sunos-lab -f "$work/id_ed25519"
  touch "$work/known_hosts" "$state"
  cat > "$work/ssh_config" <<CFG
Host *
  UserKnownHostsFile $work/known_hosts
  GlobalKnownHostsFile /dev/null
  StrictHostKeyChecking yes
CFG
  real_ssh="$(PATH="${PATH//$work\/bin:/}" command -v ssh)"
  printf '#!/bin/sh\nexec %s -F %s "$@"\n' "$real_ssh" "$work/ssh_config" > "$work/bin/ssh"
  chmod 755 "$work/bin/ssh"
}

# root on a machine this lab booted: only while it is being set up.
root_ssh() { # PORT [ssh args...]
  local port="$1"; shift
  ssh -i "$work/id_ed25519" -o IdentitiesOnly=yes -o BatchMode=yes -o LogLevel=ERROR -o ConnectTimeout=10 \
      -o UserKnownHostsFile="$work/known_hosts.setup" -o StrictHostKeyChecking=accept-new -p "$port" root@127.0.0.1 "$@"
}

# A new disk is a new machine with a new host key. Forget the old one, or ssh
# would rightly refuse to talk to what looks like an impostor.
forget() { # PORT...
  local port file
  for port in "$@"; do
    for file in "$work/known_hosts" "$work/known_hosts.setup"; do
      [ ! -f "$file" ] || ssh-keygen -q -R "[127.0.0.1]:$port" -f "$file" >/dev/null 2>&1 || true
      rm -f "$file.old"
    done
  done
}

fetch() { # URL DEST
  [ -f "$2" ] && return 0
  say "downloading $(basename "$2")"
  curl -fSL --retry 4 -o "$2.part" "$1" && mv "$2.part" "$2"
}

iso_tool() {
  for t in genisoimage mkisofs; do command -v "$t" >/dev/null 2>&1 && { echo "$t"; return; }; done
  command -v xorriso >/dev/null 2>&1 && { echo "xorriso -as mkisofs"; return; }
  die "need genisoimage, mkisofs or xorriso to build the cloud-init seed"
}

qemu_common() { # NAME
  local accel="${LAB_ACCEL:-kvm}"
  [ "$accel" != kvm ] || [ -w /dev/kvm ] || die "/dev/kvm is not usable by $(id -un). Add yourself to the kvm group, or set LAB_ACCEL=tcg (slow)."
  local cpu=host; [ "$accel" = kvm ] || cpu=max
  printf '%s ' -name "$1" -machine "pc,accel=$accel" -cpu "$cpu" -smp "${LAB_CPUS:-2}" -display none \
         -serial "file:$work/$1/serial.log" -pidfile "$work/$1/qemu.pid" -daemonize
}

running() { [ -f "$work/$1/qemu.pid" ] && kill -0 "$(cat "$work/$1/qemu.pid")" 2>/dev/null; }

wait_root() { # NAME PORT
  local i
  for i in $(seq 1 90); do root_ssh "$2" true 2>/dev/null && return 0; sleep 5; done
  tail -n 20 "$work/$1/serial.log" >&2 || true
  die "$1 did not accept SSH on port $2"
}

# Runs as root on the guest: the account ShiftMule logs in as. It has no
# password (-N: key logins only) and may sudo without one.
guest_prep() { # KEY
  cat <<PREP
set -e
PATH=/usr/sbin:/usr/bin:/sbin:\$PATH
if ! getent passwd $login >/dev/null; then
  mkdir -p /export/home
  useradd -m -d /export/home/$login -s /usr/bin/bash $login >/dev/null
  # A new account is locked. -N: no password, so key logins work and nothing else does.
  passwd -N $login >/dev/null 2>&1
fi
home=\$(getent passwd $login | cut -d: -f6)
mkdir -p "\$home/.ssh"
echo '$1' > "\$home/.ssh/authorized_keys"
chown -R $login "\$home/.ssh"; chmod 700 "\$home/.ssh"; chmod 600 "\$home/.ssh/authorized_keys"
mkdir -p /etc/sudoers.d
echo '$login ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/90-shiftmule-$login
chmod 440 /etc/sudoers.d/90-shiftmule-$login
PREP
}

record() { # NAME KIND ADDRESS PORT ZONE
  grep -v "^$1|" "$state" > "$state.new" || true
  echo "$1|$2|$3|$4|$5" >> "$state.new"
  mv "$state.new" "$state"
}

pin() { # ADDRESS PORT
  local i
  for i in $(seq 1 30); do
    if ssh-keyscan -T 5 -p "$2" -t ed25519 "$1" 2>/dev/null | grep ssh-ed25519 >> "$work/known_hosts.new"; then
      { grep -v "^\[$1\]:$2 " "$work/known_hosts" || true; cat "$work/known_hosts.new"; } > "$work/known_hosts.all"
      mv "$work/known_hosts.all" "$work/known_hosts"; rm -f "$work/known_hosts.new"; return 0
    fi
    sleep 2
  done
  die "no ed25519 host key from $1:$2"
}

write_inventory() {
  local name kind address port zone vars groups
  {
    echo "# Generated by lab.sh. Real SunOS kernels under QEMU, on loopback."
    echo "defaults: {user: $login, identity: $work/id_ed25519}"
    echo "hosts:"
    while IFS='|' read -r name kind address port zone; do
      [ -n "$name" ] || continue
      case "$kind" in
        omnios) vars="{lab_package: compress/lzip, sshd_bin: /usr/sbin/sshd}"; groups="[illumos]" ;;
        *) vars="{lab_package: shell/watch, sshd_bin: /usr/lib/ssh/sshd}"; groups="[solaris]" ;;
      esac
      [ "$zone" = "-" ] || groups="[solaris, zones]"
      echo "  $name: {address: $address, port: $port, groups: $groups, vars: $vars}"
    done < "$state"
  } > "$work/inventory.yml"
}

up_omnios() {
  local name=omni01 dir="$work/omni01"
  mkdir -p "$dir/seed"
  if ! running "$name"; then
    fetch "$OMNIOS_URL" "$images/omnios.cloud.qcow2"
    echo "$OMNIOS_SHA  $images/omnios.cloud.qcow2" | sha256sum -c --quiet - || die "the OmniOS image does not match its published SHA-256"
    if [ ! -f "$dir/disk.qcow2" ]; then
      qemu-img create -q -f qcow2 -F qcow2 -b "$images/omnios.cloud.qcow2" "$dir/disk.qcow2" 20G
      forget "$OMNIOS_PORT"
    fi
    printf 'instance-id: sunos-lab-omni01\nlocal-hostname: omni01\n' > "$dir/seed/meta-data"
    printf '#cloud-config\ndisable_root: false\nssh_authorized_keys:\n  - %s\n' "$(cat "$work/id_ed25519.pub")" > "$dir/seed/user-data"
    $(iso_tool) -quiet -output "$dir/seed.iso" -volid cidata -joliet -rock "$dir/seed/user-data" "$dir/seed/meta-data"
    # shellcheck disable=SC2046
    qemu-system-x86_64 $(qemu_common "$name") -m "${LAB_OMNIOS_MEM:-2048}" \
      -drive "file=$dir/disk.qcow2,format=qcow2,if=virtio" -drive "file=$dir/seed.iso,format=raw,if=virtio,readonly=on" \
      -netdev "user,id=n0,hostfwd=tcp:127.0.0.1:$OMNIOS_PORT-:22" -device virtio-net-pci,netdev=n0
  fi
  say "$name: waiting for SSH"
  wait_root "$name" "$OMNIOS_PORT"
  guest_prep "$(cat "$work/id_ed25519.pub")" | root_ssh "$OMNIOS_PORT" sh -s
  record "$name" omnios 127.0.0.1 "$OMNIOS_PORT" -
  pin 127.0.0.1 "$OMNIOS_PORT"
}

solaris_image() {
  if [ -n "${LAB_SOLARIS_IMAGE:-}" ]; then echo "$LAB_SOLARIS_IMAGE"; return; fi
  local img="$images/solaris-11.4.qcow2"
  if [ ! -f "$img" ]; then
    [ "${LAB_SOLARIS:-}" = accept ] || die "no Solaris image. Set LAB_SOLARIS=accept (Oracle's licence applies) or LAB_SOLARIS_IMAGE."
    fetch "$SOLARIS_URL/solaris-11.4.qcow2.zst" "$images/solaris-11.4.qcow2.zst"
    fetch "$SOLARIS_URL/solaris-11.4.qcow2.zst.1" "$images/solaris-11.4.qcow2.zst.1"
    cat "$images/solaris-11.4.qcow2.zst" "$images/solaris-11.4.qcow2.zst.1" | zstd -d -q -o "$img.part"
    echo "$SOLARIS_SHA  $img.part" | sha256sum -c --quiet - || die "the Solaris image is not the one this lab was tested with"
    mv "$img.part" "$img"; rm -f "$images/solaris-11.4.qcow2.zst" "$images/solaris-11.4.qcow2.zst.1"
  fi
  echo "$img"
}

zone_profile() { # a throwaway root password nobody knows: logins are by key or zlogin
  local hash; hash="$(openssl passwd -5 "$(openssl rand -base64 24)")"
  cat <<XML
<?xml version="1.0"?>
<!DOCTYPE service_bundle SYSTEM "/usr/share/lib/xml/dtd/service_bundle.dtd.1">
<service_bundle type="profile" name="system configuration">
  <service name="system/config-user" version="1"><instance name="default" enabled="true">
    <property_group name="root_account">
      <propval name="password" value="$hash"/><propval name="type" value="normal"/>
    </property_group></instance></service>
  <service version="1" name="system/identity"><instance enabled="true" name="node">
    <property_group name="config"><propval name="nodename" value="$ZONE_NAME"/></property_group></instance></service>
  <service name="system/console-login" version="1"><instance name="default" enabled="true">
    <property_group name="ttymon"><propval name="terminal_type" value="vt100"/></property_group></instance></service>
  <service name="system/keymap" version="1"><instance name="default" enabled="true">
    <property_group name="keymap"><propval name="layout" value="US-English"/></property_group></instance></service>
  <service name="system/timezone" version="1"><instance name="default" enabled="true">
    <property_group name="timezone"><propval name="localtime" value="UTC"/></property_group></instance></service>
  <service name="system/environment" version="1"><instance name="init" enabled="true">
    <property_group name="environment"><propval name="LANG" value="C"/></property_group></instance></service>
</service_bundle>
XML
}

up_zone() {
  local key i st; key="$(cat "$work/id_ed25519.pub")"
  # Install only a zone that does not exist yet. One that is installed, ready,
  # running or on its way between them (the machine has just booted) is left alone.
  st="$(root_ssh "$SOLARIS_PORT" "zoneadm -z $ZONE_NAME list -p 2>/dev/null" | cut -d: -f3 || true)"
  [ "$st" != incomplete ] || die "zone $ZONE_NAME is half installed. Remove it on sol114 (zoneadm -z $ZONE_NAME uninstall -F), then run up again."
  if [ -z "$st" ] || [ "$st" = configured ]; then
    say "sol114: installing non-global zone $ZONE_NAME from Oracle's package repository (several minutes)"
    zone_profile | root_ssh "$SOLARIS_PORT" "cat > /root/$ZONE_NAME-profile.xml"
    root_ssh "$SOLARIS_PORT" sh -s <<ZONE
set -e
zoneadm -z $ZONE_NAME list >/dev/null 2>&1 || zonecfg -z $ZONE_NAME <<CFG
create -b
set brand=solaris
set zonepath=/system/zones/$ZONE_NAME
set autoboot=true
set ip-type=shared
add net
set physical=net0
set address=$NET.253/24
end
commit
CFG
zoneadm -z $ZONE_NAME install -c /root/$ZONE_NAME-profile.xml > /root/$ZONE_NAME-install.log 2>&1 || { tail -20 /root/$ZONE_NAME-install.log; exit 1; }
rm -f /root/$ZONE_NAME-profile.xml
ZONE
  fi
  say "sol114$ZONE_NAME: waiting for the zone's sshd"
  # The zone boots with the machine (autoboot). Only boot it by hand if it is
  # sitting at "installed", and never mind losing a race with the system's own boot.
  for i in $(seq 1 60); do
    st="$(root_ssh "$SOLARIS_PORT" "zoneadm -z $ZONE_NAME list -p" 2>/dev/null | cut -d: -f3 || true)"
    case "$st" in
      running) break ;;
      installed) root_ssh "$SOLARIS_PORT" "zoneadm -z $ZONE_NAME boot" >/dev/null 2>&1 || true ;;
    esac
    sleep 3
  done
  for i in $(seq 1 90); do
    # Captured, not piped: under pipefail a grep that stops reading early can
    # make a successful ssh look like a failure.
    st="$(root_ssh "$SOLARIS_PORT" "zlogin $ZONE_NAME svcs -H -o state network/ssh:default" 2>/dev/null || true)"
    case "$st" in online*) break ;; esac
    sleep 5
  done
  guest_prep "$key" | root_ssh "$SOLARIS_PORT" "zlogin $ZONE_NAME sh -s"
  record "sol114$ZONE_NAME" solaris 127.0.0.1 "$ZONE_PORT" "$ZONE_NAME"
  pin 127.0.0.1 "$ZONE_PORT"
}

up_solaris() {
  local name=sol114 dir="$work/sol114" img
  mkdir -p "$dir"
  if ! running "$name"; then
    img="$(solaris_image)"
    if [ ! -f "$dir/disk.qcow2" ]; then
      qemu-img create -q -f qcow2 -F qcow2 -b "$img" "$dir/disk.qcow2"
      rm -f "$dir/lab-key-installed"
      forget "$SOLARIS_PORT" "$ZONE_PORT"
    fi
    # shellcheck disable=SC2046
    qemu-system-x86_64 $(qemu_common "$name") -m "${LAB_SOLARIS_MEM:-4096}" -rtc base=utc,clock=host,driftfix=slew \
      -global kvm-pit.lost_tick_policy=delay -vga virtio \
      -drive "file=$dir/disk.qcow2,format=qcow2,if=virtio,discard=unmap,detect-zeroes=unmap" \
      -netdev "user,id=net0,net=$NET.0/24,host=$NET.1,dhcpstart=$NET.254,ipv6=off,hostfwd=tcp:127.0.0.1:$SOLARIS_PORT-$NET.254:22,hostfwd=tcp:127.0.0.1:$ZONE_PORT-$NET.253:22" \
      -device e1000,netdev=net0
  fi
  say "$name: waiting for SSH (a first boot takes a minute or two)"
  # The prebuilt image is reachable with a key that is published beside it.
  # Use that key once, to install the lab's own, and take it off the machine.
  # A disk that already has the lab's key (any start after the first) simply
  # answers to it once the system is up.
  local published="${LAB_SOLARIS_KEY:-$images/solaris-11.4-host.id_rsa}" i
  if [ ! -f "$dir/lab-key-installed" ]; then
    [ -n "${LAB_SOLARIS_KEY:-}" ] || fetch "$SOLARIS_URL/solaris-11.4-host.id_rsa" "$published"
    chmod 600 "$published"
    for i in $(seq 1 90); do
      root_ssh "$SOLARIS_PORT" true 2>/dev/null && break
      ssh -i "$published" -o IdentitiesOnly=yes -o BatchMode=yes -o LogLevel=ERROR -o ConnectTimeout=10 \
          -o UserKnownHostsFile="$work/known_hosts.setup" -o StrictHostKeyChecking=accept-new -p "$SOLARIS_PORT" root@127.0.0.1 \
          "umask 077; mkdir -p /root/.ssh; echo '$(cat "$work/id_ed25519.pub")' > /root/.ssh/authorized_keys" 2>/dev/null && break
      sleep 5
    done
  fi
  wait_root "$name" "$SOLARIS_PORT"
  touch "$dir/lab-key-installed"
  guest_prep "$(cat "$work/id_ed25519.pub")" | root_ssh "$SOLARIS_PORT" sh -s
  record "$name" solaris 127.0.0.1 "$SOLARIS_PORT" -
  pin 127.0.0.1 "$SOLARIS_PORT"
  if want_zone; then up_zone; fi
}

cmd_up() {
  command -v qemu-system-x86_64 >/dev/null 2>&1 || die "need qemu-system-x86_64"
  prepare
  up_omnios
  if want_solaris; then up_solaris
  else say "Solaris 11.4 was not asked for (LAB_SOLARIS=accept, or LAB_SOLARIS_IMAGE): OmniOS only."; fi
  write_inventory
  say "$(grep -c . "$state") host(s) up. Next:  eval \"\$(./lab.sh env)\"  then  shiftmule ping"
}

# A machine someone else booted (CI: the vmactions action). ALIAS is an ssh
# destination that logs in as root with the caller's own ssh configuration.
cmd_adopt() {
  local name="${1:?usage: lab.sh adopt NAME solaris|omnios SSH_ALIAS}" kind="${2:?kind}" alias="${3:?ssh alias}"
  prepare
  guest_prep "$(cat "$work/id_ed25519.pub")" | ssh -o BatchMode=yes "$alias" sh -s
  local address port
  address="$(ssh -G "$alias" | awk '$1=="hostname"{print $2}')"
  port="$(ssh -G "$alias" | awk '$1=="port"{print $2}')"
  case "$address" in localhost) address=127.0.0.1 ;; esac
  record "$name" "$kind" "$address" "$port" -
  pin "$address" "$port"
  write_inventory
  say "adopted $name ($kind) at $address:$port"
}

cmd_down() {
  local name port pid i
  for name in omni01 sol114; do
    if running "$name"; then
      pid="$(cat "$work/$name/qemu.pid")"
      # Ask the system to power off, so its disks are left clean. If it does
      # not within a minute, stop the virtual machine anyway.
      port="$OMNIOS_PORT"; [ "$name" = omni01 ] || port="$SOLARIS_PORT"
      root_ssh "$port" "/usr/sbin/init 5" >/dev/null 2>&1 || true
      for i in $(seq 1 30); do kill -0 "$pid" 2>/dev/null || break; sleep 2; done
      kill "$pid" 2>/dev/null || true
      say "$name stopped"
    fi
    if [ "${1:-}" = "--disks" ]; then rm -rf "${work:?}/$name"; fi
  done
  if [ "${1:-}" = "--disks" ]; then rm -f "$state" "$work/known_hosts" "$work/known_hosts.setup" "$work/inventory.yml"; fi
}

cmd_status() {
  local name
  for name in omni01 sol114; do
    if running "$name"; then echo "$name  running  pid $(cat "$work/$name/qemu.pid")"; else echo "$name  stopped"; fi
  done
  [ ! -s "$state" ] || { echo; column -t -s'|' "$state"; }
}

cmd_sm() { ( eval "$(lab_env)"; shiftmule "$@" ); }

# Two changes made by hand, the way drift really happens: someone edits a
# config line and someone stops a service "just for now". Solaris sed has no
# -i, so the edit goes through a copy.
cmd_drift() {
  local host="${1:?usage: lab.sh drift HOST}"
  cmd_sm exec "$host" --become --apply -- \
    "sed 's/^MaxAuthTries 4\$/MaxAuthTries 9/' /etc/ssh/sshd_config > /tmp/sshd_config.drift && cat /tmp/sshd_config.drift > /etc/ssh/sshd_config && rm -f /tmp/sshd_config.drift && /usr/sbin/svcadm disable -st svc:/system/cron:default" >/dev/null
  echo "sunos: on $host, someone set MaxAuthTries 9 and stopped cron by hand."
}

cmd_shell() {
  local host="${1:?usage: lab.sh shell HOST}" port
  port="$(awk -F'|' -v h="$host" '$1==h{print $4}' "$state")"
  [ -n "$port" ] || die "no such host: $host"
  "$work/bin/ssh" -i "$work/id_ed25519" -p "$port" "$login@$(awk -F'|' -v h="$host" '$1==h{print $3}' "$state")"
}

# The walkthrough, unattended. Every step states what it expects.
cmd_check() {
  eval "$(lab_env)"
  export NO_COLOR=1
  [ -s "$state" ] || die "no hosts: run ./lab.sh up (or adopt) first"
  rm -rf "$here/.shiftmule" "$work/fetched"
  mkdir -p "$here/.shiftmule/profiles"
  printf 'policy:\n  require_change: true\n  change_pattern: "^CHG-[0-9]{4,}$"\n' > "$here/.shiftmule/profiles/prod.yaml"
  local out rc n first tarhost change=CHG-20114 name kind zone
  n="$(grep -c . "$state")"
  first="$(awk -F'|' 'NR==1{print $1}' "$state")"
  # The host that gives up its rsync: the zone when there is one.
  tarhost="$(awk -F'|' '$5!="-"{print $1}' "$state" | head -n 1)"; tarhost="${tarhost:-$first}"
  step() { echo; echo "### $*"; }
  expect() { local want="$1"; shift; set +e; out="$("$@" 2>&1)"; rc=$?; set -e; echo "$out" | tail -n 30
             [ "$rc" = "$want" ] || { echo "sunos check: FAILED — exit $rc, wanted $want: $*" >&2; exit 1; }; }
  has() { echo "$out" | grep -qF -- "$1" || { echo "sunos check: FAILED — output lacks: $1" >&2; exit 1; }; }
  lacks() { ! echo "$out" | grep -qF -- "$1" || { echo "sunos check: FAILED — output has: $1" >&2; exit 1; }; }
  card() { grep -h "\"host\":\"$1\"" .shiftmule/census/*.jsonl | tail -n 1; }

  step "ping: $n host(s) reachable"
  expect 0 shiftmule ping; has "$n reachable, 0 unreachable"

  step "census: every host says what it is, under its own /bin/sh"
  expect 0 shiftmule yard census; has "$n answered, 0 did not"
  while IFS='|' read -r name kind _ _ zone; do
    card "$name" | grep -q '"kernel":"SunOS"' || die "$name: census did not see a SunOS kernel"
    card "$name" | grep -q '"init":"smf"' || die "$name: census did not see SMF"
    card "$name" | grep -q '"arch":"amd64"' || die "$name: census did not report amd64"
    card "$name" | grep -q '"tier":"limited"' || die "$name: not in the limited tier"
    case "$kind" in
      solaris) card "$name" | grep -q '"os_id":"solaris".*"os_version":"11\.4"' || die "$name: not identified as Solaris 11.4" ;;
      omnios) card "$name" | grep -q '"os_id":"omnios"' || die "$name: not identified as OmniOS" ;;
    esac
    if [ "$zone" = "-" ]; then card "$name" | grep -q '"zone":"global"' || die "$name: global zone not reported"
    else card "$name" | grep -q "\"zone\":\"$zone\"" || die "$name: zone $zone not reported"; fi
  done < "$state"
  expect 0 shiftmule yard platforms; has "limited"

  step "contract: every host has svcs, svcadm, pkg and tar"
  expect 0 shiftmule yard contract baseline.yml; has "$n can take this playbook, 0 refused, 0 unknown"

  step "a Linux playbook is refused by name, before anything runs"
  expect 4 shiftmule run refused.yml --apply
  has "group is Linux only"; has "is not an SMF service"; has "sysctl is Linux only"; has "Nothing was run on this host"

  step "gate: apply without a change id is refused under the prod profile"
  expect 64 shiftmule --profile prod run baseline.yml --apply; has "requires a change id"

  step "canary first: $first only"
  expect 0 shiftmule --profile prod run baseline.yml --apply --change "$change" --limit "$first"
  step "then every host: file, copy, line, IPS package, SMF service"
  expect 0 shiftmule --profile prod run baseline.yml --apply --change "$change" --forks "$n"
  step "apply again: nothing left to change"
  expect 0 shiftmule --profile prod run baseline.yml --apply --change "$change" --forks "$n"
  if echo "$out" | grep -E '^\s+\S+ \S+\s+changed ' >/dev/null; then echo "sunos check: FAILED — a second apply changed something" >&2; exit 1; fi

  step "assess: all compliant"
  expect 0 shiftmule run baseline.yml --assess --forks "$n"
  step "drift on $first (a config line, and cron stopped by hand) is found"
  cmd_drift "$first"
  expect 3 shiftmule run baseline.yml --assess --forks "$n"; has "DRIFT"; has "is disabled, want online"
  step "repair, stamped with the same change"
  expect 0 shiftmule --profile prod run baseline.yml --apply --change "$change" --limit "$first"
  expect 0 shiftmule run baseline.yml --assess --forks "$n"

  step "take rsync off $tarhost with IPS; the census sees it gone"
  expect 0 shiftmule --profile prod run rsync-absent.yml --apply --change "$change" --limit "$tarhost"; has "(changed)"
  expect 0 shiftmule yard census
  card "$tarhost" | grep -q '"has_rsync":"no"' || die "$tarhost: census still sees rsync"
  step "dry run: the copy to $tarhost is now planned as tar over ssh"
  expect 0 shiftmule run baseline.yml --limit "$tarhost"; has "tar copy ./files/"
  step "someone edits a copied file on $tarhost; the tar copy finds it by SHA-256 and sends that one file"
  cmd_sm exec "$tarhost" --become --apply -- "echo 'workers = 99' >> /etc/shiftmule-lab/conf.d/app.conf" >/dev/null
  expect 0 shiftmule --profile prod run baseline.yml --apply --change "$change" --limit "$tarhost"
  has "with tar (1 of 4 item(s) sent, each checked with digest)"
  step "again: nothing to send, and the excluded file never went"
  expect 0 shiftmule --profile prod run baseline.yml --apply --change "$change" --limit "$tarhost"; has "already in sync (4 item(s) compared with digest)"
  expect 0 shiftmule exec "$tarhost" --apply -- "ls /etc/shiftmule-lab; ls -l /etc/shiftmule-lab/current.conf"
  lacks "notes.bak"; has "current.conf -> conf.d/app.conf"
  step "a copy that deletes needs rsync: refused before anything runs"
  expect 4 shiftmule run mirror.yml --apply --limit "$tarhost"; has "delete: true needs rsync on the host"
  step "fetch one file back without rsync"
  expect 0 shiftmule run fetch.yml --apply --limit "$tarhost"
  cmp -s "$work/fetched/$tarhost/role" files/role || die "the fetched file differs from the one that was sent"
  step "put rsync back on $tarhost"
  expect 0 shiftmule --profile prod run rsync-present.yml --apply --change "$change" --limit "$tarhost"; has "(changed)"
  expect 0 shiftmule yard census
  card "$tarhost" | grep -q '"has_rsync":"yes"' || die "$tarhost: rsync did not come back"
  expect 0 shiftmule run baseline.yml --assess --forks "$n"

  step "ledger verifies; evidence pack is written"
  expect 0 shiftmule audit verify; has "audit ledger intact"
  expect 0 shiftmule audit pack --change "$change"; has "evidence pack for $change"
  grep -q "$tarhost" ".shiftmule/audit/packs/$change.html"
  echo; echo "sunos check: PASS ($n host(s): $(cut -d'|' -f1 "$state" | tr '\n' ' '))"
}

case "${1:-}" in
  up) cmd_up ;;
  down) shift; cmd_down "$@" ;;
  env) lab_env ;;
  sm) shift; cmd_sm "$@" ;;
  drift) shift; cmd_drift "$@" ;;
  shell) shift; cmd_shell "$@" ;;
  status) cmd_status ;;
  check) cmd_check ;;
  adopt) shift; cmd_adopt "$@" ;;
  *) sed -n '2,24p' "$0" | sed 's/^# \{0,1\}//'; exit 64 ;;
esac
