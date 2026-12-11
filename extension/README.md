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

It is not published in any store: [build it](#build-from-source), then load it.

### Chrome

1. Extract `.output/yubal-sec-extension-<version>-chrome.zip`
2. Open `chrome://extensions/`
3. Enable **Developer mode** (toggle in the top right)
4. Click **Load unpacked** and select the extracted folder

See [Chrome's documentation](https://developer.chrome.com/docs/extensions/get-started/tutorial/hello-world#load-unpacked) for more details.

### Firefox

1. Open `about:debugging#/runtime/this-firefox`
2. Click **Load Temporary Add-on...** and select `.output/yubal-sec-extension-<version>-firefox.zip`

> [!NOTE]
> Temporary add-ons are removed when Firefox is closed. To keep it, sign the zip with your own Mozilla account for [self-distribution](https://extensionworkshop.com/documentation/publish/submitting-an-add-on/#self-distribution). Its add-on ID, `yubal-sec@hearot.github.io`, is not the one of yubal's add-on: the two can be installed side by side.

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
