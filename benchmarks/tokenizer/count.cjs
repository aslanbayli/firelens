// Benchmark-only offline meter. Its vocabulary ships in the locked npm package.
const { createRequire } = require("node:module");
const path = require("node:path");
const readline = require("node:readline");
const load = createRequire(path.resolve(process.argv[2], "package.json"));
const { getEncoding } = load("js-tiktoken");
const encoding = getEncoding("o200k_base");

const input = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
input.on("line", (line) => {
  const { text, budget } = JSON.parse(line);
  const tokens = encoding.encode(text, [], []);
  const result = { tokens: tokens.length };
  if (budget && tokens.length > budget) {
    let cutoff = budget;
    let clipped = encoding.decode(tokens.slice(0, cutoff));
    while (cutoff && (!text.startsWith(clipped) || encoding.encode(clipped, [], []).length > budget)) {
      clipped = encoding.decode(tokens.slice(0, --cutoff));
    }
    result.text = clipped;
    result.tokens = encoding.encode(clipped, [], []).length;
  }
  process.stdout.write(JSON.stringify(result) + "\n");
});
