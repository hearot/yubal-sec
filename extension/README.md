# yubal-sec browser extension

Browser extension for Chrome and Firefox. Download tracks and subscribe to playlists from YouTube and YouTube Music without copy-pasting URLs.

It is the extension of [yubal](https://github.com/guillevc/yubal), by Guillermo Alfonso Varela Chouciño, with an optional API key for [yubal-sec](https://github.com/hearot/yubal-sec). It works with both.

## Features

- One-click downloads from YouTube and YouTube Music pages
- Subscribe to playlists for automatic syncing
- Works with any yubal or yubal-sec instance (set the URL)
- Optional API key, for instances that have a login
- Only activates on YouTube pages

## Install

It is not in any store: it is published in the [releases of yubal-sec](https://github.com/hearot/yubal-sec/releases?q=Extension), those named "Extension".

### Firefox

1. Open [`yubal-sec-extension-0.1.0-firefox.xpi`](https://github.com/hearot/yubal-sec/releases/download/ext-v0.1.0/yubal-sec-extension-0.1.0-firefox.xpi) with Firefox
2. Accept the installation

The file is signed by Mozilla for [self-distribution](https://extensionworkshop.com/documentation/publish/submitting-an-add-on/#self-distribution), so it stays installed. Firefox does not update it: a new version is a new file from a later release.

> [!NOTE]
> Its add-on ID, `yubal-sec@hearot.github.io`, is not the one of yubal's add-on: the two can be installed side by side.

To try a build of your own, open `about:debugging#/runtime/this-firefox`, click **Load Temporary Add-on...** and select `.output/yubal-sec-extension-<version>-firefox.zip`: it is removed when Firefox is closed.

### Chrome

1. Download and extract [`yubal-sec-extension-0.1.0-chrome.zip`](https://github.com/hearot/yubal-sec/releases/download/ext-v0.1.0/yubal-sec-extension-0.1.0-chrome.zip) or extract `.output/yubal-sec-extension-<version>-chrome.zip` from your own build.
2. Open `chrome://extensions/` or `edge://extensions/` in Edge.
3. Enable **Developer mode** (toggle in the top right)
4. Click **Load unpacked** and select the extracted folder

If the settings have no **API key** field, check the filename. The older `yubal-extension-0.1.0-chrome.zip` on the same release lacks API key support. Disable that copy before loading the yubal-sec build.

See [Chrome's documentation](https://developer.chrome.com/docs/extensions/get-started/tutorial/hello-world#load-unpacked) for more details.

## Servers with a login

A yubal server with authentication turned on (the default of [yubal-sec](https://github.com/hearot/yubal-sec#-authentication)) only answers to who identifies. For the extension:

1. Open the web interface of your server, log in, and open **API keys** (the key icon in the header)
2. Create a key, named for example "Browser extension", and copy it
3. Paste it in the **API key** field of the extension's settings, then **Save**

The key is stored on your device only (`storage.local`): unlike the server URL, it is not synced with your browser account. It is sent to your server and nowhere else, as an `Authorization: Bearer` header. Revoke it at any time from the same page of the web interface.

Leave the field empty for servers without a login: yubal, or yubal-sec with `YUBAL_AUTH=off`. Those accept the extension as before.

## Build from source

Prerequisites: [Bun](https://bun.sh).

```bash
bun install              # install dependencies
bun run zip              # build Chrome zip
bun run zip:firefox      # build Firefox zip
```

Output zips are written to `.output/`.
