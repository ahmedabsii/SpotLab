# Deployment decision

Docker is the reproducible offline test and replay environment. The Oracle host runs a single authenticated listener under systemd. Keeping that listener in place preserves its credential delivery, SQLite state, owner-only control interface and service startup sequence. Starting a second listener on the same session would invalidate the comparison.

## Run locally

    docker compose build
    docker compose run --rm replay
    docker compose run --rm replay sh verify.sh

The build needs a network connection for the pinned Python base image and dependencies. Compose runs the resulting image offline with UID/GID 10001, a read-only root filesystem, no added volumes, no Linux capabilities and a small writable temporary filesystem. CPU architecture is selected by Docker from the base image index. The successful local run used AMD64. Oracle runs ARM64 directly with systemd. No Oracle container has been deployed.

## Operational checks

The systemd unit uses a dedicated user, strict filesystem protection, a private temporary directory, a restart policy and encrypted credentials. Use the monitor report to check its heartbeat and quote freshness. An active process by itself does not prove that messages are arriving.

Before a future production container migration, test on ARM64 with a synthetic session and disposable journal. Demonstrate an encrypted backup and restore of SQLite, including outstanding positions. Map each service identity and writable directory separately. Keep secrets out of image layers. Stop the existing listener before enabling a replacement and verify exactly one active reader. Preserve a rollback path to the systemd service. Never run the offline replay as a substitute for the monitor.
