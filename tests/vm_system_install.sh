#!/bin/sh
# Try 'sudo sh install.sh' over SSH in a throwaway Ubuntu VM, with the code of this checkout (committed or not).
#   sh tests/vm_system_install.sh
#   VM=other-name sh tests/vm_system_install.sh
# The script makes the VM, copies the code, adds your SSH key and starts the install over SSH. Answering the
# install's questions and logging in is yours. Not part of the automated tests: it needs multipass and a person.
# Run it from your own account (one that can use sudo), without sudo: it calls sudo itself where it is needed.
set -eu

VM=${VM:-ad-test}
IMAGE=${IMAGE:-24.04}
CPUS=${CPUS:-2}
MEMORY=${MEMORY:-4G}
DISK=${DISK:-20G}
PACKAGES="git python3-venv curl"
VM_USER=ubuntu
VM_HOME=/home/$VM_USER
FOLDER=agent-dashboard        # the folder made in the VM
SERVICE_USER=agent-dashboard  # install.sh's default --user
PORT=8787                     # the dashboard's default port, inside the VM
LOCAL_PORT=${LOCAL_PORT:-18787}  # the same dashboard on this server, through the SSH tunnel
READY_TRIES=30                # 2 seconds apart: a new multipass, or a new VM's sshd, takes a while to answer

die() {
    echo "$*" >&2
    exit 1
}

step() {
    printf '\n== %s\n' "$*"
}

[ $# -eq 0 ] || die "usage: sh $0   (no arguments; VM=name picks another VM name)"
[ "$(id -u)" -ne 0 ] || die "Run this without sudo, from your own account: sh $0   (the SSH key and multipass are that account's)"
SRC=$(cd "$(dirname "$0")/.." && pwd)
[ -f "$SRC/install.sh" ] && [ -f "$SRC/pyproject.toml" ] && [ -d "$SRC/agent_dashboard" ] ||
    die "$SRC is not an agent-dashboard checkout: run this script from its tests/ folder"

# What the copy below takes is looked through first: a file this account cannot read would stop it after the VM is made.
unreadable=$(find "$SRC" \( -name .git -o -name .claude -o -name .venv -o -name __pycache__ -o -path "$SRC/tests/run" \
    -o -path "$SRC/config.yaml" -o -path "$SRC/env" \) -prune -o ! -type l ! -exec test -r {} \; -print 2>&1) || :
[ -z "$unreadable" ] || die "$(id -un) cannot read all of $SRC:
$(printf '%s\n' "$unreadable" | head -n 5)
Make a copy of your own and run it there:
  mkdir -p \"\$HOME/agent-dashboard-vmtest\" && sudo tar -C '$SRC' --exclude=.venv --exclude=.claude --exclude=./tests/run -cf - . | tar -C \"\$HOME/agent-dashboard-vmtest\" -xf -"

# Asked for first: without a key there is no way to SSH in, and nothing should be made before that is known.
KEY=
for candidate in "$HOME/.ssh/id_ed25519.pub" "$HOME/.ssh/id_rsa.pub"; do
    if [ -f "$candidate" ]; then
        KEY=$candidate
        break
    fi
done
[ -n "$KEY" ] || die "No SSH public key in $HOME/.ssh. Make one, then run this again:
  ssh-keygen -t ed25519"

step "multipass"
if ! command -v multipass >/dev/null 2>&1; then
    command -v snap >/dev/null 2>&1 || die "multipass is not installed, and there is no snap to install it with: https://multipass.run"
    printf 'multipass is not installed. Run "sudo snap install multipass" now? [y/N] '
    read -r answer || answer=
    case $answer in
        y | Y | yes) sudo snap install multipass ;;
        *) die "Stopped: nothing was made." ;;
    esac
    PATH=$PATH:/snap/bin
fi
tries=0
# No access to multipass is not something waiting mends.
no_access() {
    die "$1
$(id -un) may not use multipass. Its socket belongs to one group, usually sudo
(ls -l /var/snap/multipass/common/multipass_socket): add yourself with 'sudo usermod -aG <group> $(id -un)',
log in again, and run this again. If it says the client is not authenticated: multipass authenticate"
}
until answer=$(multipass list 2>&1); do
    case $answer in
        *[Pp]"ermission denied"* | *"not authenticated"*) no_access "$answer" ;;
    esac
    tries=$((tries + 1))
    [ "$tries" -lt "$READY_TRIES" ] || no_access "multipass does not answer: $answer"
    sleep 2
done

step "VM $VM (Ubuntu $IMAGE)"
if multipass info "$VM" >/dev/null 2>&1; then
    die "A VM named $VM exists already. Delete it (multipass delete --purge $VM) or pick another name (VM=... sh $0)."
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

multipass launch "$IMAGE" --name "$VM" --cpus "$CPUS" --memory "$MEMORY" --disk "$DISK"
echo "If a later step fails, remove the VM before running this again: multipass delete --purge $VM"

step "packages in the VM: $PACKAGES"
multipass exec "$VM" -- sudo apt-get update
# shellcheck disable=SC2086  # the list is split into one argument per package on purpose
multipass exec "$VM" -- sudo DEBIAN_FRONTEND=noninteractive apt-get install -y $PACKAGES

step "copying $SRC"
# .venv, tests/run, config.yaml and env stay here too: a local environment and local settings have no place in the test VM.
tar -C "$SRC" --exclude=.git --exclude=__pycache__ --exclude=.claude --exclude=.venv --exclude=./tests/run --exclude=./config.yaml --exclude=./env \
    -czf "$work/code.tar.gz" .
# Through stdin: the snap build of multipass cannot read /tmp or hidden folders itself.
multipass transfer - "$VM:$VM_HOME/code.tar.gz" <"$work/code.tar.gz"
multipass exec "$VM" -- mkdir -p "$VM_HOME/$FOLDER"
multipass exec "$VM" -- tar -xzf "$VM_HOME/code.tar.gz" -C "$VM_HOME/$FOLDER"

step "SSH key $KEY"
multipass exec "$VM" -- sh -c "cat >>$VM_HOME/.ssh/authorized_keys" <"$KEY"
address=$(multipass exec "$VM" -- hostname -I)
IP=${address%% *}
[ -n "$IP" ] || die "The VM reports no address: see 'multipass info $VM'."

target=$VM_USER@$IP
install="cd $FOLDER && sudo sh install.sh"
delete="multipass delete --purge $VM"

# A known_hosts of this run only: a later VM may get the same address with another host key.
vm_ssh() {
    ssh -o StrictHostKeyChecking=accept-new -o "UserKnownHostsFile=$work/known_hosts" -o ConnectTimeout=5 "$@"
}

# The VM stays, for a look or another try.
failed() {
    printf "\n%s\nThe VM is kept.\n  install again:  ssh -t %s '%s'\n  delete the VM:  %s\n" "$1" "$target" "$install" "$delete" >&2
    exit "$2"
}

step "waiting for SSH on $IP"
tries=0
until vm_ssh "$target" true; do
    tries=$((tries + 1))
    [ "$tries" -lt "$READY_TRIES" ] || failed "No SSH connection to $target." 1
    sleep 2
done

step "install over SSH"
cat <<EOF
Watch these while it runs:
a. agy install question: "Install it now for $SERVICE_USER with its official installer? [y/N]" appears for
   Antigravity CLI (after the same question for Claude Code). Answer y: the install goes on.
b. agy login (opens after Claude Code's; it closes by itself once you are signed in):
   good: it prints a URL and takes the code you paste back.
   bad:  it tries to open a browser, hangs or fails. Copy the terminal output.

EOF
status=0
vm_ssh -t "$target" "$install" || status=$?
[ "$status" -eq 0 ] || failed "The install failed (exit $status)." "$status"

cat <<EOF

The install finished. Still to check:

c. The login is kept. This must not ask you to log in again:
     ssh -t $target 'sudo -u $SERVICE_USER -i /home/$SERVICE_USER/.local/bin/agy'
d. A Gemini agent answers. From this server:
     ssh -L $LOCAL_PORT:127.0.0.1:$PORT $target
   and open http://127.0.0.1:$LOCAL_PORT . Browsing from another computer, run this there too:
     ssh -L $LOCAL_PORT:127.0.0.1:$LOCAL_PORT <your login on this server>
   Set one agent to a Gemini model and send it a short message.

When done, on this server:
     $delete
EOF
