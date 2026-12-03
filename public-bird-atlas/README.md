# Bird Atlas public address

The public site serves the home station’s live detection log, sightings register, field guide and OLED status. The Sites worker forwards public GET and HEAD requests to the home server’s existing HTTPS origin under `/live/`. Recording requests support byte ranges.

The public nginx server includes `origin/live-locations.conf`, with `__STATION_SITE__` replaced by the absolute path to the active station’s `atlas/site` directory. It allows GET and HEAD on named assets and station read endpoints. The sole write route accepts same-origin settings saves and forwards them to the recorder website’s password-protected endpoint. The station stores a salted password verifier in its private profile volume.

Set `BIRD_ATLAS_STATION_ORIGIN` in the build environment to your own HTTPS gateway URL including its `/live` path. Supply the hosting manifest for your deployment in `.openai/hosting.json`. Run `npm run build` and `npm run validate`. The gateway renderer substitutes the public dashboard hostname into the nginx allowlist.
