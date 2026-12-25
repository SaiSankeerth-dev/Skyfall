# Skyfall Companion Extension (No Port 9222 Needed)

Load once in your regular signed-in Chrome or Edge so Skyfall can click and read DOM elements (including open Shadow DOM & same-origin iframes) directly in your open tabs:

1. Open `chrome://extensions` (or `edge://extensions`).
2. Turn **Developer mode** **On**.
3. Click **Load unpacked** and select the `extension` folder inside your Skyfall installation (e.g. `%USERPROFILE%\Skyfall\extension` — or click **`•••` → Guide → Copy Folder** inside Skyfall).

Skyfall listens only on `ws://127.0.0.1:9223` and rejects connections from regular `http://` or `https://` web pages.
