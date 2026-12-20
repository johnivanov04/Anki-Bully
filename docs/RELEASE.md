# Release guide

A repeatable checklist for publishing a version of Anki Bully. Work through it
top to bottom, and stop at any failing step. Commands run from the repository
root with the dev environment active.

`X.Y.Z` is the new version (for example `0.3.0`); `X.Y.W` is the previous one.

## v0.3.0 progress

| Step | Status |
|---|---|
| 1. Preflight | CI green on `03fc972` (run 50653129494, all ten jobs). **Re-run on the release commit.** |
| 2. Automated checks | Done locally on the release changes (see RELEASE-READINESS.md) |
| 3. Manual verification | macOS done. **Windows and Linux not done**; the release notes say so |
| 4. Version and changelog | Done: 0.3.0 everywhere; changelog entry written ("prepared 2026-12-20, not yet released") |
| 5. Package and checksum | Built and checked: `anki_bully-0.3.0.ankiaddon`, SHA-256 `7eacf29d410bb78d6d0d4d9167bb25ea761d09da65950278f96ac1617e9b5c7d`. Rebuild from the tagged commit and compare |
| 6. Tag and GitHub release | Not done |
| 7. AnkiWeb | Not done; listing drafted |
| 8. After release | Not done; announcement drafted |

## 1. Preflight

- [ ] `main` is up to date, `git status` is clean, and GitHub CI is green for
      the commit you're releasing. That covers:
  - lint, types and tests on Python 3.12 and 3.13
  - real-Qt tests on Linux, macOS and Windows against Anki 25.7.5 and 26.9.4
  - the package build
  - the isolated install/upgrade/removal test
- [ ] No open issue is labelled as a release blocker.
- [ ] The `CHANGELOG.md` entry for X.Y.Z lists every user-visible change.
- [ ] The measurement contract (`docs/ANALYTICS.md`) and `docs/PRIVACY.md`
      still describe the code.
- [ ] Storage schema versions (`ANALYTICS_SCHEMA_VERSION`,
      `TIMINGS_SCHEMA_VERSION` in `anki_bully/core/storage.py`) are unchanged,
      or a migration and its tests are included. Note any change in the
      release notes: an older version can't read data written by a newer
      schema (see Rollback).

## 2. Automated checks (local)

```bash
ruff check . && ruff format --check . && mypy && pytest
```

Real Qt, both supported Anki versions, each with the Qt it bundles:

```bash
for v in 25.7.5 26.9.4; do
  python3.13 -m venv /tmp/anki-$v
  /tmp/anki-$v/bin/python -m pip install --group dev --group anki -c tools/ci/anki-$v.txt
  QT_QPA_PLATFORM=offscreen /tmp/anki-$v/bin/python -m pytest
  /tmp/anki-$v/bin/python -m mypy
done
```

Isolated, headless real-Anki runs. Each uses a new throwaway base folder and
never your own Anki. Use a fresh folder name every time.

```bash
SITE=$(/tmp/anki-26.9.4/bin/python -c "import sysconfig; print(sysconfig.get_paths()['purelib'])")
export QT_QPA_PLATFORM=offscreen
/tmp/anki-26.9.4/bin/python tools/headless/run_phase4.py  "$SITE" /tmp/ab-release-p4
/tmp/anki-26.9.4/bin/python tools/headless/run_phase5.py  "$SITE" /tmp/ab-release-p5
/tmp/anki-26.9.4/bin/python tools/headless/run_install.py "$SITE" /tmp/ab-release-install
```

Repeat with the 25.7.5 environment. On macOS you can also use the installed
app's packages (`/Applications/Anki.app/Contents/Resources/app_packages`) with
`uv run -p 3.13 --no-project python ...`. All must report `0 failed`.

## 3. Manual verification

Automated tests can't see notifications or hear speech, and they run
offscreen. Before a release, a person checks each platform the release notes
call supported or tested.

**Use a separate Anki data folder**, never your real profile:
- macOS: `open -n -a Anki --args -b ~/AnkiBullyTest`
- Windows: `"C:\Program Files\Anki\anki.exe" -b "%USERPROFILE%\AnkiBullyTest"`
- Linux: `anki -b ~/AnkiBullyTest`

Setting the `ANKI_BASE` environment variable to the folder works too. Close
your normal Anki first; otherwise a second Anki may just bring the first one
to the front.

In that test Anki: Tools → Add-ons → Install from file… → the built
`dist/anki_bully-X.Y.Z.ankiaddon`, then restart. Add a few cards.

| Check | Expect |
|---|---|
| Review, then wait past 60 s on a card | A notice appears over the review and doesn't take keyboard focus (typing still works in Anki). |
| Switch to another app for 10 s, come back | One message, not a second one on return. |
| Settings → Alerts → Test voice (voice on, volume 50%) | You hear a sample. If not, the status line explains why (Linux: is speech-dispatcher installed?). |
| Settings → Alerts → Test notification (OS notifications on) | A system notification, or "aren't available on this system" with the message shown in Anki. |
| OS notifications on, switch away for 10 s | A system notification while away (or the notice when you return). |
| Take a 1-minute break | Nothing is detected for a minute. The menu shows the time left. |
| Settings in light and dark mode (Anki Preferences → Appearance) | Readable, no fixed colors. Every tab fits at the default size. |
| Settings → Your data → Save focus analytics, review a few cards, open the Focus Report | Today shows the session. Switching periods works, in light and dark. |
| Export CSV… to your Documents or Downloads folder, then again to the same file | Both succeed; the second asks before replacing. |
| Delete focus data…, Reset learned timings… | Confirm first, then the report is empty. |
| Tools → Add-ons → select Anki Bully → Delete, restart | The add-on is gone, and its folder is in the Trash or Recycle Bin. |

Record the results (platform, OS version, Anki version, pass/fail) in the
release notes' "Tested on" section. Also work through
[DEVELOPMENT.md](DEVELOPMENT.md) rows 74–93 on at least one platform.

Platform notes for testers:
- **Windows:** check notifications with Focus Assist / Do Not Disturb off.
  Speech uses the system's voices (Settings → Time & language → Speech).
- **Linux:** say which desktop (GNOME, KDE, …) and X11 or Wayland. Without
  a tray (stock GNOME), OS notifications fall back to the in-Anki notice,
  which is expected. Speech needs `speech-dispatcher` plus a voice such as
  `espeak-ng`.
- **Wayland:** check that switching to another app is detected at all and
  report what you see. It hasn't been verified yet.

## 4. Version and changelog

```bash
# Same version in all three places (a test enforces it):
#   pyproject.toml            version = "X.Y.Z"
#   anki_bully/__init__.py    __version__ = "X.Y.Z"
#   anki_bully/manifest.json  "human_version": "X.Y.Z"
```

- [ ] The changelog entry is headed `## X.Y.Z: <title> (prepared YYYY-MM-DD,
      not yet released)`. When publishing, change the parenthesis to the
      release date: `(YYYY-MM-DD)`.
- [ ] Update the status line in `README.md` and the table in
      `docs/ROADMAP.md`.
- [ ] Run the full checks again (step 2, at least the first command) and
      commit: `Release X.Y.Z`.

## 5. Package and checksum

```bash
python tools/package_addon.py                         # dist/anki_bully-X.Y.Z.ankiaddon + .sha256
python tools/package_addon.py --check dist/anki_bully-X.Y.Z.ankiaddon
unzip -l dist/anki_bully-X.Y.Z.ankiaddon              # source, config, manifest, user_files/README.txt only
```

The build refuses mismatched versions and broken modules, and never includes
`meta.json`, user data, caches or symlinks. It's reproducible: the same commit
gives the same bytes, so anyone can rebuild it and compare checksums. CI
uploads its build as the `anki_bully-package` artifact; it should match yours.

Build releases from a clean checkout (`git clone` into a new folder), not from
a development folder symlinked into Anki.

## 6. Tag and GitHub release

```bash
git tag -a vX.Y.Z -m "Anki Bully X.Y.Z"
git push origin main vX.Y.Z
```

On GitHub → Releases → Draft a new release:
- Tag `vX.Y.Z`; title `Anki Bully X.Y.Z`. Tick "pre-release" for betas.
- Notes: start from `docs/launch/github-release-notes.md`, then the changelog
  entry and the "Tested on" results.
- Attach `anki_bully-X.Y.Z.ankiaddon` and `anki_bully-X.Y.Z.ankiaddon.sha256`.

## 7. AnkiWeb

From Anki's add-on documentation (<https://docs.ankiweb.net/addons/sharing>):
the package is a zip of the add-on folder's contents with **no top-level
folder and no `__pycache__`**, uploaded with the **Upload** button at
<https://ankiweb.net/shared/addons>. `tools/package_addon.py` produces exactly
that.

1. Sign in to AnkiWeb with the project's account, then go to
   <https://ankiweb.net/shared/addons>.
2. First release: **Upload**. Later releases: open the existing add-on's
   page and upload the new file there, so users keep the same add-on code and
   get it as an update.
3. Fill in the fields from `docs/launch/ankiweb-listing.md`: title, tags,
   support and source links, and the description (check how it renders in
   the preview). If the form asks for supported Anki versions, enter 25.07
   as the minimum. The package's `manifest.json` also says
   `min_point_version: 250700`.
4. Note the add-on's code (the number in its URL). Replace the
   `‹ANKIWEB_CODE›` placeholders in `docs/launch/` with it, and add it to
   `README.md` → Installation.
5. Install it from AnkiWeb in a test Anki data folder (step 3), restart, and
   check that Tools → Add-ons shows the right version and that it works.

The AnkiWeb pages linked above don't document size limits, description
markup, version fields or screenshot rules; follow what the upload form shows.

## 8. After release

- [ ] Publish the announcement drafts (`docs/launch/`) where planned. Only
      claim what the release notes say was tested.
- [ ] Watch the issue tracker for a few days, especially reports from
      platforms that weren't checked by hand.

## Rollback

If a release turns out to be broken:

1. **AnkiWeb:** upload the previous version's package
   (`anki_bully-X.Y.W.ankiaddon` from its GitHub release) to the same add-on
   page. Users get it as an ordinary update. Their settings (`meta.json`)
   and data (`user_files/`) are kept across updates.
2. **GitHub:** edit the broken release, mark it as a pre-release and say at
   the top what's wrong and which version to use; or delete the release (the
   tag can stay). Point the README at the working version.
3. **File installs:** users reinstall the previous package with Install from
   file; settings and data are kept.
4. **Data written by a newer schema:** an older version doesn't read or
   modify it. The Focus Report says the data was saved by a newer version,
   and nothing is lost; it's readable again after upgrading. So a release
   that changes a schema version needs extra care. Prefer fixing forward
   (X.Y.Z+1) over rolling back across a schema change.
5. Fix forward in a new patch release, and add a regression test for what
   broke.
