# Releasing ytmine

These steps need your own accounts, so only the owner can do them. Everything else is already set up: the release workflow, the packaging script and the tests.

## One-time setup: PyPI

1. Sign in at https://pypi.org (create a free account if you have none, and turn on two-factor login).
2. Go to Your projects, then Publishing, then "Add a new pending publisher". Fill in:
   - PyPI project name: `ytmine`
   - Owner: `Soarcross`
   - Repository name: `ytmine`
   - Workflow name: `release.yml`
   - Environment name: `pypi`
3. On GitHub, open the repository's Settings, then Environments, and create an environment called `pypi`. Adding yourself as a required reviewer is optional but gives you a last chance to stop a release.

No API token is needed. The workflow logs in to PyPI with a short-lived GitHub identity (trusted publishing).

## Every release

1. Pick the new version, for example `0.2.0`.
2. Change it in both places. They must match, or the workflow stops:
   - `src/ytmine/__init__.py` (`__version__`)
   - `extension/manifest.json` (`"version"`)
3. Run the tests and commit.
4. Tag and push:

   ```bash
   git tag v0.2.0
   git push origin main v0.2.0
   ```

5. Open the Actions tab and watch "Release". It builds the sdist and wheel, checks them with `twine check`, uploads them to PyPI, and creates a GitHub release with the Python files and the extension zip attached.
6. Check https://pypi.org/project/ytmine/ and try `pipx install ytmine` on a clean machine.

A version cannot be uploaded to PyPI twice. If a release fails halfway, bump the version and tag again.

## Chrome Web Store

1. Register as a Chrome Web Store developer at https://chrome.google.com/webstore/devconsole. There is a one-time registration fee of 5 USD.
2. Build the zip:

   ```bash
   python scripts/package_extension.py
   ```

   It writes `dist/ytmine-extension-<version>.zip`. The script removes the `"key"` field from the manifest, because the store refuses uploads that have it. The same zip is attached to each GitHub release.
3. In the developer dashboard choose New item and upload the zip.
4. Fill in the listing: a description, at least one screenshot, and the 128 px icon (already in the zip).
5. Privacy answers:
   - Single purpose: show ytmine's captions on YouTube videos and send the word you click to the local ytmine program, so you can mine it into Anki.
   - Data collected: none. The extension talks only to the ytmine server on your own computer (127.0.0.1 or localhost) and runs on youtube.com pages. Nothing goes to the developer or to any other server.
   - Permissions: `storage` keeps the server address, pairing token and hotkeys. `nativeMessaging` lets the extension start the local ytmine program. The localhost host permissions are for talking to it. The youtube.com content script draws the captions.
   - Remote code: none. All code is in the zip.
6. Submit for review. Reviews usually take a few days.

### After the first upload

The store gives the extension its own ID, different from the unpacked one. The native host only trusts IDs it knows, so it must be told:

1. Copy the ID from the developer dashboard (32 lowercase letters).
2. Put it in `STORE_EXTENSION_IDS` in `src/ytmine/nativehost.py`, for example `STORE_EXTENSION_IDS = ("abcdefghijklmnopabcdefghijklmnop",)`.
3. Release again (the steps above). Users then run `ytmine --browser-start on` once, which rewrites the host manifest with the new ID.
4. Update the README's extension section to link the store page.

## Edge Add-ons

Microsoft Edge Add-ons is free. Register at https://partner.microsoft.com/dashboard/microsoftedge and upload the same zip. Edge assigns its own ID, so add it to `STORE_EXTENSION_IDS` too.
