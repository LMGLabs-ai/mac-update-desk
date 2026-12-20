# Mac Update Desk

Review Homebrew updates in a native macOS window or in Terminal.
The default command only asks Homebrew for its report. No background job is installed.

## Native app

On macOS 13 or later, use a trusted checkout with the Swift compiler,
Apple’s developer tools, Python 3.9 or newer and Homebrew owned by your login.
Run `./build-app.sh` from this folder. Each build prints a new local path.
Open **Update Desk.app** there. The build uses an ad hoc signature for local
testing. It is not notarized for distribution.

1. The app scans when opened. Search by name or select individual updates.
   **Select All** selects eligible apps and developer tools. With a search,
   **Select Visible** adds only eligible matches. **Select all apps** applies
   only to visible, eligible Homebrew casks.
   Clearing a search keeps previous selections.
2. Choose **Why?** for held items. They cannot be installed through the app.
3. Choose **Review updates** to see every selection, including hidden matches.
   Save your work and close affected apps. **Install updates** starts a real
   Homebrew upgrade. **Cancel** returns to the list without installing.
4. The window checks each item with a Homebrew dry run, then rechecks its
   versions before upgrading it. A blocked item is skipped. Ordinary package
   failures allow the next item to proceed. Timeouts or lost trust stop the batch.
5. The queue starts the next item automatically, with tools before apps.
   The progress bar counts processed items, including failures and skips.
   Each row shows its stage. Speed estimates include dependency downloads
   and appear only when partial download files grow between samples.
   Cached or short downloads may show no speed. Homebrew does not provide
   a reliable total size here, so rows show stages instead of percentages.
6. Leave the app open until verification finishes. Open **Last batch** for
   per-item results while the window remains open. Updated means no longer
   reported outdated. Unverified means the final check failed or still
   listed the item. If a selection changes,
   check again and review the new list. Some installers require interaction
   or lack checksums and may need to be handled separately.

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
`/usr/bin/python3 -I desk.py --pick`. For a report without a prompt, run from this directory:

```sh
/usr/bin/python3 -I desk.py
```

The report uses Homebrew's available metadata. Automatic Homebrew self-update
is disabled. Refresh metadata separately with `brew update` when appropriate.
That command can change Homebrew and taps. A greedy scan includes self-updating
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
  latest or HEAD builds and already installed targets are review only.
  Use each ID once. The picker exits without prompting if every item is held.
- Homebrew manages dependencies, builds and binary downloads. This tool
  does not cover other apps, the App Store, macOS or other package managers.

A second scan checks the selection before upgrading. Mixed batches recheck casks again before installing them. Formulae run first,
then casks. A final scan checks whether the selected IDs disappeared from
the outdated report. This does not prove a particular version was installed.
If a step fails, inspect Homebrew before retrying. Changes may be partial.

## Development

Run `/usr/bin/python3 -I -m unittest discover` and
`/bin/zsh -n 'Update Desk.command'`. Tests use synthetic package data
and an injected command runner. A macOS test measures a local temporary
file with the system lsof utility. Timeout tests start short-lived local Python
processes. The launcher test runs zsh and Python with a pseudo-terminal to
check Ctrl-C and Return handling. No package installation is needed for tests.
