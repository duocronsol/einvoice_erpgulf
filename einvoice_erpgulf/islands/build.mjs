#!/usr/bin/env node
// Builds this app's desk islands (Vue Component fields) with framework's island
// preset and toolchain, so the app installs no node packages of its own.
//
//     node einvoice_erpgulf/islands/build.mjs [--dev] [--force]
//
// `bench build` runs it through the "build" script in the app's package.json.
// A build whose inputs match the last one reuses its output.
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const preset = path.resolve(here, "../../../frappe/ui/vite/island");
const load = (file) => import(pathToFileURL(path.join(preset, file)).href);

const { buildIslands } = await load("index.js");
const { islandsUnchanged } = await load("inputs.js");
const { TOOLCHAIN_ROOT, installToolchain, toolchainResolver } = await load("toolchain.js");

/** Island name (the Vue Component field's Options) → entry file. */
const ISLANDS = {
	"einvoice_erpgulf.einvoice_lines": path.join(here, "einvoice_lines/einvoice_lines.island.js"),
};

const options = {
	app: "einvoice_erpgulf",
	root: TOOLCHAIN_ROOT,
	subdir: "island",
	entries: ISLANDS,
	production: !process.argv.includes("--dev"),
	stampInputs: true,
};

if (!process.argv.includes("--force") && islandsUnchanged(options)) {
	console.log("[island] einvoice_erpgulf islands are unchanged since the last build, so reusing them");
	process.exit(0);
}
installToolchain();
await buildIslands({ ...options, plugins: [toolchainResolver([here])] });
