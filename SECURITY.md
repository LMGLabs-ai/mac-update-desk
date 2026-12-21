# Trust boundaries

Run only from a reviewed checkout controlled by your account. Never run as
root. The launcher uses isolated Python and the program invokes a fixed
Homebrew path with argument arrays and a limited environment. It validates
package identifiers, suppresses raw command output and does not store reports.
The program checks the Homebrew executable and parent directories before use.
It trusts root, the current account and the macOS admin group for directory
writes. The executable must belong to this account and prohibit group and
other writes. On Intel Macs, `/usr/local/bin/brew` may be a symlink owned
by root or the current account that resolves to `/usr/local/Homebrew/bin/brew`.
The target executable must still belong to the current account.

These checks do not validate ACLs, every helper, or changes between inspection
and execution. Homebrew can still write caches and logs and access the network.
Shell history and process lists may expose package names.

The installer uses the login account’s home directory and rejects a conflicting
`HOME`. It checks the same Homebrew paths and permissions as the updater.
On Apple silicon, use native processes. Rosetta sessions are rejected.
Apple’s compiler and signing tools receive only the account home, user and
login names, per-user temporary directory, system search path and locale.
Homebrew also receives its binary directory and explicit settings including
`HOMEBREW_NO_INSTALL_CLEANUP=1`. Old versions and cached downloads may
remain until you choose to clean them up. Neither the app nor the Terminal
updater forwards shell overrides such as `HTTPS_PROXY`, `SSL_CERT_FILE` or
`HOMEBREW_CASK_OPTS`. Homebrew can still read its own configuration files.

Update Desk keeps only the last 64 KiB of upgrade diagnostics in memory
to recognize common errors. It shows short recovery messages and discards
the raw text. A background helper may keep running after Homebrew exits.

During a native window upgrade, the updater samples open files in the
current Homebrew process group using /usr/sbin/lsof. It measures growth
of writable .incomplete files without opening them. Paths stay in memory
and are never included in progress messages. A failed sample omits the
speed estimate and does not stop an upgrade.

Trust in Homebrew, its configuration, taps, dependencies and upstream
publishers is required even for discovery. A short package name does not
prove its origin. Check provenance separately. Cask upgrades request checksums
and no forced app quitting. If cask pin metadata is missing, the updater
requires Homebrew 5.1.14 or newer and checks `brew list --cask --pinned`.
Checksums alone do not establish publisher identity.
The program does not request administrator access. Installers can execute
code, change shared files or require authorization. Stop on unexpected prompts.

An allowlist limits direct requests only. Homebrew can change dependencies
and dependents. The selection check cannot lock versions or prevent concurrent
changes. Avoid automatic updates for critical tools, services and runtimes.
There is no rollback. On timeout, Ctrl-C, hangup or termination during a command,
the tool requests termination of its process group, then attempts to stop
survivors after two seconds. Detached or privileged installers can survive.
A force-quit can bypass cleanup entirely. Check for active work before repeating an operation.

## Dependency locks

Only the interactive window offers to unlock a dependency. It compares
Homebrew's named dry-run diagnostic with the pinned and outdated inventories,
the linked core formula and installed dependents. It rebuilds this plan
before making changes. The helper passes validated names as separate
arguments and never executes a command suggested in diagnostic text.
The confirmation is a UI safeguard within your own account.

Before unlocking, Update Desk records only the approved formula names in
`~/Library/Application Support/Update Desk/restore-pins.json` in a private
directory. A directory lock serializes participating Update Desk operations.
Other Homebrew processes do not share this lock. Do not run parallel
upgrades or change pins externally during recovery.

If pin restoration cannot be verified, further installs stop. After any
active installers finish, the next window scan retries missing pins.
Recovery can change pins even during a scan. It never resumes upgrades
or downgrades packages. A failed upgrade can leave newer versions
installed. If recovery continues to fail, inspect the recorded names and
Homebrew's pinned list locally before making manual changes. Keep the
record private. Do not delete it without verifying the pins.

## Reporting security concerns

Use [GitHub’s private reporting form](https://github.com/LMGLabs-ai/mac-update-desk/security/advisories/new)
when available. During private testing you can also reply privately to the
maintainer who shared the test link. If neither route is available, open
an issue requesting a private contact without describing the problem.
Keep credentials, local inventories, machine paths and sensitive logs private.

## Installation and updates

Review the installer and build inputs in your chosen revision before running it.
The one-line command removes its temporary checkout on shell exit. The
installer builds with Apple’s tools inside a private temporary folder
under `~/Applications`. It verifies the app’s ad hoc signature before
moving it into place. The installer cleans up after success, build errors
and ordinary interruptions. A forced kill or power loss can leave files behind.
This checks bundle integrity only. It does not authenticate a publisher or
provide Apple notarization. The installer leaves existing copies in place
and does not add login items, schedules or unattended updates.

### Checks for Update Desk itself

The initial checkout and the bundled public verification key are trust
anchors. Inspect them before first use. On request the app reads version
tags from the fixed LMGLabs-ai/mac-update-desk HTTPS repository using
system Git and your configured Git authentication. GitHub receives these
requests. Package inventory is not included.

The helper uses macOS OpenSSH to verify the annotated tag signature in the
Git namespace against the installed release-signers file. The signed tag
binds the version, notes and commit. Installation fetches and verifies the
same tag object again. Missing signatures, a changed selection, a different
signing key, and non-increasing versions or build numbers stop installation.
Key rotation requires a separately reviewed manual reinstall.

After approval, the helper extracts a fixed set of build files from the
signed commit. Those files run as your account. Review the source if you
are uncertain about the publisher or the changes. The helper verifies the
built bundle, exchanges it with the installed copy on the same volume and
keeps the old version for recovery. The developer signature on the release
tag does not provide Apple notarization. Local account integrity, the
developer toolchain, Git configuration and protection of the release key
remain essential.

Never paste credentials into an install command, a bug report, or a chat.

macOS may ask for App Management permission to replace other apps.
Check the requesting app and the update you initiated in System Settings →
Privacy & Security → App Management. A rebuilt ad hoc app may require a
new decision. Decline unexpected requests and keep macOS protections enabled.

## Native window

The local app bundles the Python updater and sends selections through a
private process pipe. The window can start an upgrade after confirmation.
The window blocks closing and quitting during work. Stop queue asks the
updater to terminate its current command and skip remaining items. Check
for partial changes before retrying. The updater compares the displayed package IDs, versions and hold status
against fresh reports before handing the selected IDs to Homebrew. Other
programs running as your account can still invoke Homebrew directly.
The window is a convenience, not an authorization boundary. Use a trusted
local build and keep its bundle under your control.
