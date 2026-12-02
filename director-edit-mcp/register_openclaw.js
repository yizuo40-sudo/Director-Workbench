const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const here = __dirname;
const config = JSON.parse(fs.readFileSync(path.join(here, "openclaw-mcp-registration.json"), "utf8"));
const openclaw = "E:\\LocalAI\\Agents\\OpenClaw\\Runtime\\Global\\node_modules\\openclaw\\openclaw.mjs";
const run = spawnSync(process.execPath, [openclaw, "mcp", "set", "director_edit", JSON.stringify(config)], {
  stdio: "inherit",
  env: process.env,
});
if (run.error) throw run.error;
process.exit(run.status ?? 1);
