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

The installer checks the same Homebrew paths and permissions as the updater.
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
and no forced app quitting. Checksums alone do not establish publisher identity.
The program does not request administrator access. Installers can execute
code, change shared files or require authorization. Stop on unexpected prompts.

An allowlist limits direct requests only. Homebrew can change dependencies
and dependents. The selection check cannot lock versions or prevent concurrent
changes. Avoid automatic updates for critical tools, services and runtimes.
There is no rollback. On timeout, Ctrl-C, hangup or termination during a command,
the tool requests termination of its process group, then attempts to stop
survivors after two seconds. Detached or privileged installers can survive.
A force-quit can bypass cleanup entirely. Check for active work before repeating an operation.

Report security concerns privately through the hosting platform's private
reporting channel when available. Do not post credentials, local inventories,
machine paths or sensitive logs in public issues.

## Installation and updates

Review the installer and build inputs in your chosen revision before running it.
The one-line command removes its temporary checkout on shell exit. The
installer builds with Apple’s tools inside a private temporary folder
under `~/Applications`. It verifies the app’s ad hoc signature before
moving it into place. The installer cleans up after success, build errors
and ordinary interruptions. A forced kill or power loss can leave files behind.
This checks bundle integrity only. It does not authenticate a publisher or
provide Apple notarization. The installer leaves existing copies in place
and does not add any login items or automatic self-updates.

If a GitHub link is unavailable, check that you have access to the repository.
Never paste credentials into an install command, a bug report, or a chat.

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
