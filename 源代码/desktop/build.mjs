#!/usr/bin/env node
/**
 * Build a portable, native-architecture Windows desktop app without network access.
 *
 * It copies the local Electron runtime (default: reused from the already-installed
 * Alice桌宠 node_modules; override with ELECTRON_DIST), and installs the desktop app
 * (main/preload/splash/assets) under resources/app. The executable keeps its
 * upstream electron.exe filename so Windows SmartScreen does not treat a renamed,
 * unsigned copy as a brand-new unknown binary; the shortcut (启动创作台.lnk) gives it
 * the proper name and custom icon and passes resources/app explicitly.
 * The Python backend and projects remain in this workspace and are located through
 * resources/app/runtime-config.json.
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const workspace = path.resolve(here, "..");
const appName = "llama-ccp";
const outDir = path.join(workspace, "dist", "llama-ccp-win32-arm64");
const electronCandidates = [
  process.env.ELECTRON_DIST,
  path.join(workspace, "node_modules", "electron", "dist"),
  "D:\\Users\\ASUS\\Desktop\\Alice桌宠\\node_modules\\electron\\dist",
].filter(Boolean);
const electronDist = electronCandidates.find((dir) => fs.existsSync(path.join(dir, "electron.exe")));
if (!electronDist) {
  console.error("找不到 Electron 运行时。请设置 ELECTRON_DIST 指向包含 electron.exe 的 dist 目录。");
  process.exit(1);
}

function readPeMachine(exePath) {
  const fd = fs.openSync(exePath, "r");
  const header = Buffer.alloc(1024);
  fs.readSync(fd, header, 0, 1024, 0);
  fs.closeSync(fd);
  const peOffset = header.readUInt32LE(0x3c);
  return header.readUInt16LE(peOffset + 4);
}
const machine = readPeMachine(path.join(electronDist, "electron.exe"));
if (machine !== 0xaa64) {
  console.error(`Electron 运行时不是 ARM64（PE machine=0x${machine.toString(16)}），与目标电脑不匹配。`);
  process.exit(1);
}

console.log("Electron runtime:", electronDist);
console.log("Output:", outDir);
fs.rmSync(outDir, { recursive: true, force: true });
fs.mkdirSync(outDir, { recursive: true });

const keepLocales = new Set(["zh-CN.pak", "zh-TW.pak", "en-US.pak", "en-GB.pak"]);
let copied = 0, bytes = 0;
function copyTree(src, dst, rel = "") {
  fs.mkdirSync(dst, { recursive: true });
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    const relPath = rel ? `${rel}/${entry.name}` : entry.name;
    const source = path.join(src, entry.name);
    let target = path.join(dst, entry.name);
    // Keep resources/default_app.asar: when the executable is named electron.exe,
    // Electron uses it as the boot shim and then loads the app path we pass.
    if (relPath.startsWith("resources/default_app.asar.unpacked")) continue;
    if (relPath === "locales" || relPath.startsWith("locales/")) {
      if (entry.isFile() && !keepLocales.has(entry.name)) continue;
    }
    if (entry.isDirectory()) {
      copyTree(source, target, relPath);
    } else if (entry.isFile()) {
      fs.copyFileSync(source, target);
      copied += 1;
      bytes += fs.statSync(target).size;
    }
  }
}
copyTree(electronDist, outDir);

const appDir = path.join(outDir, "resources", "app");
fs.mkdirSync(appDir, { recursive: true });
for (const filename of ["main.js", "preload.js", "splash.html", "package.json"]) {
  fs.copyFileSync(path.join(here, filename), path.join(appDir, filename));
}
fs.mkdirSync(path.join(appDir, "assets"), { recursive: true });
for (const filename of ["icon.ico", "icon.png", "icon-512.png"]) {
  const source = path.join(here, "assets", filename);
  if (fs.existsSync(source)) fs.copyFileSync(source, path.join(appDir, "assets", filename));
}
fs.writeFileSync(
  path.join(appDir, "runtime-config.json"),
  JSON.stringify({ backendDir: workspace, builtAt: new Date().toISOString(), arch: "arm64", electron: "45.8.2" }, null, 2) + "\n",
  "utf8",
);
const exePath = path.join(outDir, "electron.exe");
if (!fs.existsSync(exePath)) {
  console.error("未生成可执行文件：", exePath);
  process.exit(1);
}
const exeMachine = readPeMachine(exePath);
let total = 0;
function sizeOf(dir) {
  let sum = 0;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    sum += entry.isDirectory() ? sizeOf(full) : fs.statSync(full).size;
  }
  return sum;
}
total = sizeOf(outDir);
console.log(`OK: ${exePath}`);
console.log(`exe machine=0x${exeMachine.toString(16)} (${exeMachine === 0xaa64 ? "ARM64 native" : "unexpected"}) · copied files=${copied} · total size=${(total / 1024 / 1024).toFixed(1)} MB`);
