#!/usr/bin/env node
// Verify that npm run commands mentioned in operational docs exist in package.json.
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
let root = join(here, "..", "..");
const args = process.argv.slice(2);
const flag = args.indexOf("--root");
if (flag !== -1 && args[flag + 1]) root = args[flag + 1];

const pkg = JSON.parse(readFileSync(join(root, "frontend", "package.json"), "utf8"));
const scripts = new Set(Object.keys(pkg.scripts ?? {}));

const files = [join(root, "README.md"), join(root, "asset", "docs", "README.md")];
const ops = join(root, "asset", "docs", "03-开发与运行");
if (existsSync(ops)) {
  for (const name of readdirSync(ops)) {
    if (name.endsWith(".md")) files.push(join(ops, name));
  }
}

const pattern = /npm run ([\w:.-]+)/g;
const problems = [];
for (const file of files) {
  if (!existsSync(file)) continue;
  const lines = readFileSync(file, "utf8").split(/\r?\n/);
  lines.forEach((line, index) => {
    for (const match of line.matchAll(pattern)) {
      if (!scripts.has(match[1])) {
        const shown = relative(root, file).replaceAll("\\", "/");
        problems.push(`${shown}:${index + 1} npm run ${match[1]}`);
      }
    }
  });
}

if (problems.length) {
  console.error("文档引用了 package.json 中不存在的脚本：");
  for (const problem of problems) console.error("  " + problem);
  process.exit(1);
}
console.log(`文档命令检查通过：${files.length} 份文档，${scripts.size} 个脚本`);
