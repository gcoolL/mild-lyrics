# What runs on the web

- [worker/](worker/README.md): the Cloudflare Worker. Animated covers for Discord, the
  rooms behind the editor's multiplayer, listen along, the phone remote and Mild
  Connect, the shared splitting dictionary, and the plugin list. Deployed from its own
  folder: `cd server/worker && npx wrangler deploy`.

Plugins are published with `python tools/publish_plugin.py <folder>`.
