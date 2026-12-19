#!/usr/bin/env bash
# make-inventory.sh — write inventory.yml for the 25-server tutorial.
#
#   ./make-inventory.sh --rehearse HOST [--user NAME]   25 entries, all served by one machine
#   ./make-inventory.sh --live DOMAIN   [--user NAME]   25 real servers: web01.DOMAIN ... db05.DOMAIN
#
# Rehearsal gives every entry its own scratch folder on HOST (root: /tmp/shiftmule-rehearsal/NAME),
# so the whole tutorial can be practised with one spare machine. Live sets root to "" — the
# playbook then manages the real /etc on each server.
set -o errexit -o nounset -o pipefail

mode="${1:-}"; target="${2:-}"; user="${USER}"
[[ "${3:-}" == "--user" ]] && user="${4:?--user needs a name}"
if [[ "$mode" != "--rehearse" && "$mode" != "--live" ]] || [[ -z "$target" ]]; then
  sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 64
fi
if [[ -e inventory.yml ]]; then echo "inventory.yml exists — move it away first" >&2; exit 1; fi

entry() {  # name group
  if [[ "$mode" == "--rehearse" ]]; then
    printf '  %s: {address: %s, groups: [%s], vars: {root: /tmp/shiftmule-rehearsal/%s, role: %s}}\n' "$1" "$target" "$2" "$1" "$2"
  else
    printf '  %s: {address: %s.%s, groups: [%s], vars: {root: "", role: %s}}\n' "$1" "$1" "$target" "$2" "$2"
  fi
}
{
  printf '# 25 servers: 10 web, 10 app, 5 db.   Check it:  shiftmule hosts   shiftmule ping all --forks 8\n'
  printf 'defaults:\n  user: %s\n  identity: ~/.ssh/id_ed25519\nhosts:\n' "$user"
  for i in $(seq -w 1 10); do entry "web$i" web; done
  for i in $(seq -w 1 10); do entry "app$i" app; done
  for i in $(seq -w 1 5);  do entry "db0${i#0}" db; done
} > inventory.yml
echo "wrote inventory.yml (25 hosts, $([[ $mode == --rehearse ]] && echo "rehearsal on $target" || echo "live under $target"))"
