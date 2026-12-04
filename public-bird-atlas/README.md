# Bird Atlas online address

There is one Bird Atlas website on the MacBook Air. The online address is a thin forwarding proxy to the same app opened by [http://bird-atlas/](http://bird-atlas/). Both addresses show the same combined microphone activity, selector, register, guide, settings and original/enhanced recordings. No public dashboard build or separate public observation store is deployed.

The forwarding worker permits the site's named assets and APIs and forwards them through the existing HTTPS origin under `/live/`. The origin proxy passes page and read requests to the bookmark gateway on loopback port 18767. Settings changes and live-feed grants use the existing station password online; the private bookmark also supports the owner's verified tailnet identity. Cookies, arbitrary authorization headers and client-supplied owner headers are not passed through the public proxy. Recording requests retain byte ranges and stream without buffering.

Set `BIRD_ATLAS_STATION_ORIGIN` in the build environment to your own HTTPS gateway URL including its `/live` path. Supply the hosting manifest for your deployment in `.openai/hosting.json`. Build the proxy with `bash scripts/build.sh` and validate it with `node scripts/validate-artifact.mjs`. The gateway renderer substitutes your public dashboard hostname into the nginx allowlist. The proxy contains no separate dashboard or station database. Its optional cache serves only reviewed public artwork.

Use the [home website updater](../station-container/README.md#update-both-home-dashboards) for normal website changes. Its bundle contains one `site/` directory. Deployment verifies matching assets, combined day/register data and original/enhanced playback through both gateways, then retains the previous working release and restore configuration.

Content-versioned public PNG artwork is cached at the forwarding edge after its SHA-256 prefix is verified. Cached artwork uses `Cache-Control: public, max-age=31536000, immutable`; `X-Bird-Atlas-Cache` reports `HIT` or `MISS`. Live data, settings, recording requests, ranges, and responses carrying cookies stay outside this artwork cache.

The proxy build prewarms only the exact current woodland background, keyed by its SHA-256 version. This is an immutable artwork cache, not another dashboard: unknown content versions continue to the home site. `X-Bird-Atlas-Cache-Tier: prewarmed` identifies that direct response. Keep its cached bytes identical to the home asset when refreshing this entry.
