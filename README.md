# Tabla — Home Assistant app

Add this repository in Home Assistant (Settings → Apps → App store → ⋮ → Repositories):

    https://github.com/kirko-art/tabla-ha-app

Then install **Tabla**, start it and open it from the sidebar.

## Releasing a new version

1. Bump `version` in `tabla/config.yaml` and add a section to `tabla/CHANGELOG.md`.
2. Create a GitHub release with tag `v<version>` (e.g. `v0.1.2`).
3. The *Build and publish* action builds the images for amd64 and aarch64 and pushes them to GHCR.
4. Home Assistant shows the update under Settings → Apps.
