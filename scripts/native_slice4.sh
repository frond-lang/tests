#!/usr/bin/env bash
# Error propagation, asynchronous calls, deferred cleanup and local functions.
exec bash "$(dirname "$0")/run_native_cases.sh" native_slice4
