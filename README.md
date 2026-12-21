# Mac Update Desk — Homebrew GUI for macOS

See which Homebrew apps and developer tools are out of date. Review pinned
dependencies before you upgrade and see a separate result for every item.
Use the native SwiftUI window or the included command-line tools.

**Beta 0.3.3 (build 11)** · macOS 13+ · Free · [MIT license](LICENSE)

[Install on Mac](#install) · [Watch the 20-second demo](https://lmglabs-ai.github.io/mac-update-desk/) · [First run](#first-run) · [Terminal](#terminal-launcher) · [Roadmap](ROADMAP.md) · [Security](SECURITY.md)

<p align="center">
  <a href="https://lmglabs-ai.github.io/mac-update-desk/#guide">
    <img src="docs/images/demo.gif" width="720" alt="Mac Update Desk walkthrough with sample data showing selection, a shared pinned dependency and individual update progress">
  </a>
</p>

[View the full-size window](docs/images/overview.png) or [try the interactive example](https://lmglabs-ai.github.io/mac-update-desk/#guide) without installing anything.
If the project helps you, star it on GitHub or [tell us what to improve](CONTRIBUTING.md).

## What can I update?

- **Apps and tools managed by Homebrew.** Search casks and formulae, select
  one or several, and review the list before installing. Mac App Store
  purchases, macOS updates and other package managers are outside its scope.
- **Tools with pinned dependencies.** See what a tool needs, which other
  packages use it, and whether to update, re-lock or skip it.
- **Update Desk itself.** [Check for signed releases](#updating-update-desk)
  separately from Homebrew upgrades.

Prefer Terminal? [Print a report](#terminal-launcher) without installing
anything or [automate updates for named formulae](#batch-and-automatic-updates).
The app installs no background scheduler.

## Install

You’ll need macOS 13 or later, [Homebrew](https://brew.sh/) installed under
your own account, and Apple’s Command Line Tools or Xcode with Swift, Git
and `/usr/bin/python3` (3.9 or newer). Use native Terminal on Apple silicon.
Use Homebrew 5.1.14 or newer for cask updates.

The installer builds **Update Desk.app** locally in **~/Applications**.
The build is ad hoc signed and has no Apple notarization. Keep macOS
protections enabled. Read the [security notes](SECURITY.md) before installing.

Review the [pinned source](https://github.com/LMGLabs-ai/mac-update-desk/tree/b9465dbb4f08f4761002f42b1a573708ebdb2b0a)
before pasting this **one line** into Terminal (zsh or bash). It checks out that revision
in a temporary folder, runs its installer and removes the checkout on exit.
It clears custom SDK and toolchain settings inside the command so Apple’s
Git and Python launchers can find the default developer tools.
The pinned README contains local instructions only. The app and installer
are identical in both revisions.

```sh
(d=$(/usr/bin/mktemp -d) && trap '/bin/rm -rf -- "$d"' EXIT && trap 'exit 130' INT && trap 'exit 143' TERM && trap 'exit 129' HUP && unset SDKROOT DEVELOPER_DIR TOOLCHAINS SWIFT_EXEC && /usr/bin/git clone -qn https://github.com/LMGLabs-ai/mac-update-desk.git "$d" && /usr/bin/git -C "$d" checkout -q --detach b9465dbb4f08f4761002f42b1a573708ebdb2b0a && /usr/bin/python3 -I "$d/install.py")
```

To install from a local checkout, review [the installer](install.py),
[build script](build-app.sh), [app](UpdateDesk.swift), [icon generator](AppIcon.swift),
[Homebrew helper](desk.py) and [app updater](self_update.py). From the root of this checkout, run
`/usr/bin/python3 -I install.py`.

Open **Update Desk** from Spotlight or Finder. The installer doesn’t launch
the app, run Homebrew or request administrator access. On a shared Mac, use
the account that owns Homebrew.

<details>
<summary>Compatibility, GitHub sign-in and troubleshooting</summary>

If you see a Rosetta warning, quit Terminal, clear **Open using Rosetta**
in Finder’s Get Info window for Terminal if available, then reopen it.

The Apple silicon build targets standard ARM64 on macOS 13 or newer.
Testing used an M4 Mac mini. Other Apple silicon models and Intel Macs
have not been tested individually. This is a Mac app. iPhone and iPad
aren’t supported.

The action bar uses Liquid Glass when built with a compatible Swift 6.2+
toolchain and macOS 26 SDK and run on macOS 26 or later. Older systems
use standard materials. Reduce Transparency or Increase Contrast switches
the bar to an opaque background.

If the outdated report omits an app’s pin status, Update Desk checks
Homebrew’s pinned app list.
It treats matching short names as pinned even when the tap or capitalization
differs. If it can’t establish eligibility, it keeps the app locked or stops
the check.
For older Homebrew releases, run `brew update` and check again.

**If GitHub asks you to sign in**, use an account with repository access.
Follow [GitHub’s HTTPS sign-in instructions](https://docs.github.com/en/get-started/git-basics/caching-your-github-credentials-in-git)
for GitHub CLI or Git Credential Manager. With GitHub CLI, run `gh auth login`,
choose HTTPS and allow Git to use your sign-in. Keep passwords and tokens
out of the install command. If you prefer, download the reviewed source ZIP
while signed in, extract it and use the local instructions above.

**Can’t find the app?** In Finder, press **Shift-Command-G** and enter
`~/Applications`. If the build failed, check that `xcrun --find swiftc` and
`/usr/bin/python3 --version` work in Terminal.

To see the version and build number, choose **Update Desk → About Update Desk**.
Finder’s **Command-I** shows the version.

If the installer rejects your Applications folder, select `~/Applications`
in Finder and press **Command-I**. Under **Sharing & Permissions**, confirm
you own the folder and only your account has write access. If the folder
is shared or links elsewhere, check with its owner before changing anything.
Run the installer from a normal login session with your account’s usual home
folder.

**To reinstall**, quit Update Desk and move the existing app aside first.
**To uninstall**, move `~/Applications/Update Desk.app` to the Trash.
Removing the app leaves packages managed by Homebrew in place.

</details>

## Updating Update Desk

1. Open the copy in **~/Applications**. Choose **Check app version…** at
   the bottom of the list or **Check for Updates…** in the Update Desk menu.
   Choose **Cancel** or press Escape to stop the check and keep your selection.
   **Check Again** (⌘R) rescans Homebrew packages and clears your selections.
2. Read the signed release notes, compare the versions and, if you like,
   follow **Review source on GitHub**. Choose **Not now** to leave the
   installed copy unchanged.
3. **Install and Restart** verifies the release again, builds it locally,
   keeps the previous copy and reopens Update Desk. No Homebrew packages
   are upgraded. Once installation starts, you can’t cancel it.
   Keep the window open while it builds. If the new copy
   can’t launch, choose **Quit Update Desk** and reopen it from
   **~/Applications** before checking packages again.

App checks are manual and need GitHub access over HTTPS. For a private
repository, configure Git sign-in as described above. Beta builds can
receive newer beta and stable versions. Stable builds only check stable
versions. Copies older than 0.2.5 need one manual reinstall first.

To restore the previous version, quit Update Desk and move the current
app aside. In the latest **Update Desk Backup** folder under
**~/Applications**, rename **Update Desk.app.backup** to **Update Desk.app**
and move it back to **~/Applications**. Old backup folders can be moved
to the Trash once you are satisfied with the new version.

## First run

To try the beta safely, open **Review updates** and cancel before installing.
For a real upgrade, start with a noncritical tool. Homebrew may also change
related packages. Update Desk cannot roll back package upgrades.

1. Open **Update Desk** from Spotlight or Finder. The first scan lists only
   Homebrew packages. App Store apps, macOS updates and other software
   managers are outside its scope. **Check Again** uses local metadata.
   Update Desk disables automatic Homebrew refreshes. To get newer package
   information, run `brew update` in Terminal first. This can change Homebrew
   and its taps.
2. Press ⌘F to search or choose **Select All** to include every eligible
   app and developer tool. **Select Visible** adds matching items and keeps
   earlier selections. The bottom bar counts selected updates hidden by
   search. Press Escape in the search field to clear it. **Why?** explains
   locked rows.
   The window uses Homebrew’s standard scan by default. To see additional
   apps, enable **Include self-updating apps**. This clears
   the selection and rescans. In this mode only tools can be selected in
   bulk. Compare each app’s version on disk before selecting it individually.
3. Choose **Review updates**. **Cancel review** stops the dependency check.
   Once the list appears, check all selections, including any hidden by
   search. Choose **Cancel** to leave without installing.
4. Save your work and close affected apps. Choose **Install updates** or
   review the dependency options below. Homebrew can run installers. Read
   the [trust boundaries](SECURITY.md) before proceeding.

### Resolve dependencies

**Review updates** checks selected tools with a Homebrew dry run. If a tool
needs a newer version of a locked dependency, the sheet shows the installed
and available versions, the tools requesting the change and other installed
packages Homebrew says use it. Projects and services outside Homebrew may
also depend on these versions. If you're unsure why a tool is locked, skip it.

<p align="center">
  <img src="docs/images/review.png" width="530" alt="Review sheet showing two tools that need a newer version of a pinned dependency, with choices to re-lock, leave unlocked or skip">
</p>

- **Update & Re-lock** updates the listed dependencies once, verifies their
  active versions, locks them at the new versions and retries your selection.
- **Keep Unlocked** updates them and leaves them unlocked for future updates
  only if the entire queue is verified as updated.
- **Skip Blocked Updates** leaves the locks in place and processes other
  selected items. **Cancel** closes the review without starting the queue.

A pin prevents Homebrew from upgrading a package. Restoring it locks the
currently installed version. It does **not** roll back a version change.
If the queue is interrupted, let active installers finish and choose
**Check Again**. The next window scan retries unfinished pin recovery.
Avoid concurrent Homebrew work until that finishes.

Only verified, linked Homebrew core formulae qualify for unlocking. If
Homebrew keeps older copies, Update Desk reviews the active linked version
and checks it again before upgrading. Other blockers stay subject to the
normal per-item checks. Terminal commands and unattended updates never
unlock dependencies.

### What the queue shows

If a selected version changes before the queue starts, Update Desk shows
**No updates started**. Choose **Check Again** and review the new versions.

<p align="center">
  <img src="docs/images/queue.png" width="626" alt="Dark mode queue with one tool awaiting verification, another downloading at an estimated 8.4 MB per second and two apps waiting">
</p>

| Stage | What happens |
| --- | --- |
| Resolving dependencies | The queue shows the dependency name, stage and estimated download speed when available. Selected items stay queued until their own checks begin. |
| Checking | After a full selection check, each item gets a dry run and a targeted version check. Tools run before apps. |
| Downloading and installing | One item runs at a time. Speed estimates include dependencies. Cached or short downloads may finish between samples. |
| Awaiting verification | The upgrade command finished. One final scan verifies the results and refreshes the list. |
| Results | **Last update** keeps the last batch’s results and any error, even after a new scan. |

During a scan or update, the window stays open. Choose **Stop scan** or
**Stop queue** to interrupt it. Confirm **Stop updates** only if needed.
Stopping a queue may leave partial changes. **Last update** keeps the reason
for earlier failures. It marks unfinished work **Interrupted**, items still
awaiting a check **Unverified**, and items that never started **Skipped**.
If the updater exits unexpectedly, times out or fails a safety check,
the window keeps each item’s last known state and stops automatic checks.
Check for running installers and partial changes before choosing **Check Again**.
Stopping during final verification leaves pending items **Unverified**.

The progress bar counts processed items, including skips and failures.
Homebrew can update a selected tool while updating its locked dependencies.
Update Desk checks the linked version and confirms the tool is no longer
outdated. For a keg-only tool that Homebrew leaves unlinked, the exact
requested version must be installed and the final scan must agree.
This exception never authorizes unlocking a dependency. Other packages
that disappear from the outdated list before their turn are marked **Skipped**.
A blocked package can also be skipped while the queue continues. A timeout or a
failed safety check stops the remaining queue. If a command fails, check for
partial changes before retrying. Some apps need an interactive installer or
lack a required checksum.

When replacing an app, macOS may ask for permission to manage other apps.
If you see **Operation not permitted**, check **System Settings → Privacy
& Security → App Management**. Verify the requesting app and the update
you started before granting access. Rebuilding or reinstalling Update Desk
may prompt another check. If you’re unsure, decline and use the app’s
own updater. See [Apple’s privacy settings guide](https://support.apple.com/guide/mac-help/mchl211c911f/mac).

**Updated** means the package left Homebrew’s outdated report. It doesn’t
guarantee a particular installed version. Self-updating apps can have older
Homebrew receipts than the versions on disk.

### Disk space and network settings

Update Desk disables automatic Homebrew cleanup. Old versions and downloads
can take up space. Preview what [Homebrew cleanup](https://docs.brew.sh/Manpage#cleanup-options-formulacask-)
would remove with `brew cleanup --dry-run`. Run `brew cleanup` separately
only if you want to remove those files.

Update Desk leaves out shell settings for proxies, custom certificates and
cask install locations. If your network or app folder depends on these
settings, use Homebrew directly in your configured Terminal session.

## Terminal launcher

Use a Mac with Apple's developer command line tools (Python 3.9 or newer)
and a standard, trusted Homebrew installation owned by your login. Use native
Terminal on Apple silicon. Read [the trust boundaries](SECURITY.md) before running.

1. Open **Update Desk.command** in Finder from a trusted local checkout.
   If macOS blocks it, leave the protection in place and review the source.
2. Review the installed and available versions. Enter numbers separated by
   spaces or commas, such as `2 5`, or press Return to cancel.
3. Save your work, close affected apps and check the list again.
   Type **UPDATE** to proceed. Leave Terminal open until the result appears.

From a reviewed local checkout, run the interactive picker in Terminal with
`/usr/bin/python3 -I desk.py --pick`. For a report without a prompt, run the following command from that directory.

```sh
/usr/bin/python3 -I desk.py
```

The report and picker explain why each **[review only]** item is locked.
The report uses Homebrew's available metadata. Automatic Homebrew self-update
is disabled. Refresh metadata separately with `brew update` when appropriate.
That command can change Homebrew and taps. Terminal scans include self-updating
casks, whose installed receipts can differ from the app on disk.

## Batch and automatic updates

Both commands below can install software immediately. Replace the examples
with exact IDs you trust from your own report.

```sh
/usr/bin/python3 -I desk.py --apply formula:jq cask:rectangle
/usr/bin/python3 -I desk.py --auto formula:jq formula:tree
```

- `--apply` requires every named package to be eligible.
- `--auto` is for repeat use with your own scheduler. Only named formulae
  qualify. Missing, current and held entries are skipped. It can accept
  future major releases. Use absolute paths in a scheduler and avoid overlapping jobs.
- Neither command upgrades everything. Pinned entries, qualified tap names,
  unknown cask pin status, nonstandard names, versions with spaces,
  unusual version strings, latest or HEAD builds and already installed targets
  are review only.
  Use each ID once. The picker exits without prompting if every item is held.
- Homebrew manages dependencies, builds and binary downloads. This tool
  does not cover other apps, the App Store, macOS or other package managers.

A second scan checks the selection before upgrading. Mixed batches recheck
casks again before installing them. Formulae run first,
then casks. A final scan checks whether the selected IDs disappeared from
the outdated report. This does not prove a particular version was installed.
If a step fails, inspect Homebrew before retrying. Changes may be partial.

## Beta feedback

[Report a bug](https://github.com/LMGLabs-ai/mac-update-desk/issues/new/choose) with
your Update Desk version, macOS version, Mac chip, steps and the message you
saw. Omit account details, paths, package inventories and raw logs. For
security concerns, use the [private reporting instructions](SECURITY.md#reporting-security-concerns).

## Development

From a local checkout, run the tests and build a standalone app.

```sh
/usr/bin/python3 -I -B -W error -m unittest discover
/bin/zsh -n 'Update Desk.command'
/bin/zsh -n build-app.sh
/bin/zsh -f test-window.sh
/bin/zsh -f build-app.sh
```

The build prints the path to a new app inside `build/`. The tests use
synthetic package data, disposable folders, and short-lived local processes
to exercise download measurement, cancellation, timeouts and installer
safeguards. The Swift test runs the window controller with a simulated
updater. The tests don’t open the app or upgrade packages.

### Preparing a release

Update the version and build number in `build-app.sh` and this README.
Check the website release, requirements and copyable command separately.
The site links to the source pin from the signed beta README. Keep the
previous site version until its replacement is published and verified.
Remove the previous pinned-source link and one-line command. Keep the
same version, build number and beta label in both revisions.
Commit the tested source with local installation steps only. In a second
commit, change only this README to add the one-line command and source
link, both pointing to the full SHA of the source commit. From a clean
checkout with both commits available, run
`/usr/bin/python3 -I -B verify-release.py`. The check verifies the entire command,
source link, pinned ancestor, version and build number. It also rejects
nested installer commands and differences outside the README.
For a stable release, omit the beta label in both revisions. Verify Issues
before publication. Enable and check private security reporting when the
repository becomes public.

For each release increase both the three-part version and build number.
Set the bundle’s UpdateDeskBeta flag to match the README. Create an SSH-signed
annotated Git tag on the verified release commit using the designated release
key. Use vX.Y.Z-beta for a beta or vX.Y.Z for a stable version. The tag message
is the plain-text release note shown before installation. Verify the signature
with the bundled release-signers file. Push the tag only when that release
is ready to be offered to users. Never move an existing release tag.

## License

[MIT](LICENSE) · Copyright © 2026 LMGLabs.ai
