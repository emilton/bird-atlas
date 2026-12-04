const path = require("node:path");
const {execFileSync} = require("node:child_process");
module.exports = name => execFileSync("python3", ["-B", "-c",
  `import sys; sys.path.insert(0, sys.argv[1]); import site_assets; print(site_assets.${name}())`,
  path.join(__dirname, "..")], {encoding:"utf8"});
