#!/bin/zsh
# Double-click in Finder to bring the streaming host up.
cd "$(dirname "$0")"
/usr/bin/python3 antropy_launch.py "$@"
echo
read -k 1 "?Press any key to close."
