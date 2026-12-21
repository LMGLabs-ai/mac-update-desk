# Mac Update Desk roadmap

[Beta 0.3.3](https://github.com/LMGLabs-ai/mac-update-desk/releases/tag/v0.3.3-beta)
is available as a local build. These are priorities for testing and exploration.
They have no promised release dates.

## Help test the beta

- **Compatibility.** We’ve tested on an Apple silicon Mac mini. Reports from
  Intel Macs, other Apple silicon models and macOS 13–15 would help.
- **Dependency review.** Can you tell which tools share a pin and what
  skipping or re-locking will do? You can cancel before changing anything.
- **Keyboard and accessibility.** Try selecting items, opening the review
  and cancelling using only the keyboard. Tell us where focus gets lost.

## Packaging work to explore

- A Developer ID signed, notarized disk image that can be installed without a local build.
- A Homebrew tap with clear ownership of upgrades and uninstall behavior.
  We want to avoid two updaters managing the same copy.

[Report a problem](https://github.com/LMGLabs-ai/mac-update-desk/issues/new/choose)
or [contribute a test](CONTRIBUTING.md). Keep personal data out of reports.
