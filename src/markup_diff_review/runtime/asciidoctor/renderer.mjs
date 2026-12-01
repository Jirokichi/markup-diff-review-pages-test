/**
 * Markup Diff Review専用の固定オプションでAsciiDocをHTML5へ変換する。
 */
import {
  AbstractNode,
  convertFile,
  getVersion,
  LoggerManager,
  MemoryLogger,
} from "@asciidoctor/core";
import { mkdir, writeFile } from "node:fs/promises";
import { dirname } from "node:path";

// docinfo/CSSはallow-uri-readを確認しないため、正規化後の入口で遮断する。
// このrenderer専用プロセスだけに適用し、ローカルファイルの処理へは委譲する。
const readLocalAsset = AbstractNode.prototype.readAsset;
/**
 * URIを外部取得へ渡さず、ローカルアセットだけ元の処理で読み込む。
 * @param {string} path 属性展開とパス正規化を終えた読み込み先。
 * @param {object|boolean} options Asciidoctor.jsの読み込みオプション。
 * @returns {Promise<string|null>} ローカルファイル本文、または読み込み不可のnull。
 */
AbstractNode.prototype.readAsset = async function (path, options = {}) {
  // 固定Asciidoctor.jsの公開判定を使い、https:/等の変形URIも同様に拒否する。
  if (this.isUri(path)) {
    this.logger.warn("外部コンテンツの読み込みを遮断した。");
    return null;
  }
  return readLocalAsset.call(this, path, options);
};

function parseArguments(values) {
  const parsed = new Map();
  for (let index = 0; index < values.length; index += 2) {
    const name = values[index];
    const value = values[index + 1];
    if (!name?.startsWith("--") || value === undefined) {
      throw new Error("変換引数が不正である。");
    }
    parsed.set(name.slice(2), value);
  }
  for (const required of ["source", "base-dir", "output"]) {
    if (!parsed.has(required)) {
      throw new Error(`必須引数がない: ${required}`);
    }
  }
  return parsed;
}

async function main() {
  if (process.argv.length === 3 && process.argv[2] === "--version") {
    process.stdout.write(
      JSON.stringify({
        success: true,
        node_version: process.versions.node,
        asciidoctor_version: getVersion(),
      }),
    );
    return;
  }
  const startedAt = performance.now();
  const argumentsMap = parseArguments(process.argv.slice(2));
  const logger = MemoryLogger.create();
  LoggerManager.setLogger(logger);
  const converted = await convertFile(argumentsMap.get("source"), {
    backend: "html5",
    base_dir: argumentsMap.get("base-dir"),
    safe: "safe",
    standalone: true,
    to_file: false,
    attributes: {
      "allow-uri-read!": "",
      "data-uri!": "",
      reproducible: "",
      "webfonts!": "",
    },
  });
  const diagnostics = logger.getMessages().map((message) => ({
    severity: String(message.getSeverity()).toUpperCase(),
    text: message.getText(),
  }));
  // ERRORだけなら生成HTMLを保持し、回復不能な診断だけを失敗にする。
  const failures = diagnostics.filter(({ severity }) =>
    ["FATAL", "FAILED"].includes(severity),
  );
  if (failures.length > 0) {
    const failure = new Error(
      failures.map(({ severity, text }) => `${severity}: ${text}`).join("; "),
    );
    failure.diagnostics = diagnostics;
    throw failure;
  }
  const convertedHtml = String(converted ?? "");
  if (convertedHtml.trim() === "") {
    const failure = new Error("standalone HTMLが空である。");
    failure.diagnostics = diagnostics;
    throw failure;
  }
  const status = diagnostics.some(({ severity }) => severity === "ERROR")
    ? "degraded"
    : "success";
  // 元画面iframeを開いた場合も、生成HTMLから外部リソースへ通信させない。
  const contentSecurityPolicy =
    '<meta http-equiv="Content-Security-Policy" content="default-src \'self\' data:; img-src \'self\' data:; media-src \'self\' data:; style-src \'self\' \'unsafe-inline\'; script-src \'none\'; connect-src \'none\'; frame-src \'none\'; object-src \'none\'">';
  const output = convertedHtml.replace("<head>", `<head>\n${contentSecurityPolicy}`);
  await mkdir(dirname(argumentsMap.get("output")), { recursive: true });
  await writeFile(argumentsMap.get("output"), output, "utf8");
  process.stdout.write(
    JSON.stringify({
      success: true,
      status,
      node_version: process.versions.node,
      asciidoctor_version: getVersion(),
      output_file: argumentsMap.get("output"),
      diagnostics,
      elapsed_ms: performance.now() - startedAt,
    }),
  );
}

try {
  await main();
} catch (error) {
  const message = error instanceof Error ? error.message : String(error);
  const diagnostics = Array.isArray(error?.diagnostics) ? error.diagnostics : [];
  process.stdout.write(
    JSON.stringify({ success: false, error: message, diagnostics }),
  );
  process.exitCode = 1;
}
