#!/bin/zsh -f
cd -- "${0:A:h}" || exit 1
unset SDKROOT DEVELOPER_DIR TOOLCHAINS SWIFT_EXEC
# Let Python handle Ctrl-C while the launcher stays open for its message.
trap ':' INT
/usr/bin/python3 -I ./desk.py --pick
result=$?
trap - INT
read -r '?Press Return to close.'
exit "$result"
