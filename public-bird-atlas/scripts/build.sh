#!/usr/bin/env bash
set -euo pipefail

project_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
dist_root="$project_root/dist"

rm -rf "$dist_root"
mkdir -p "$dist_root/server" "$dist_root/.openai"
node --input-type=module - "$project_root/worker/index.js" "$dist_root/server/index.js" <<'JS'
import { readFileSync, writeFileSync } from "node:fs";
const [source, output] = process.argv.slice(2);
const origin = new URL(process.env.BIRD_ATLAS_STATION_ORIGIN);
if (origin.protocol !== "https:" || origin.username || origin.password || origin.search || origin.hash) {
  throw new Error("Set BIRD_ATLAS_STATION_ORIGIN to the HTTPS station origin and path.");
}
const url = origin.href.replace(/\/$/, "");
writeFileSync(output, readFileSync(source, "utf8").replace('"__STATION_ORIGIN__"', () => JSON.stringify(url)));
JS
node "$project_root/scripts/prime-artwork.mjs"
cp "$project_root/.openai/hosting.json" "$dist_root/.openai/hosting.json"

echo "Built $dist_root"
