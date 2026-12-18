# Third-party components

## Graphify

FireLens depends on [graphifyy 0.9.130](https://pypi.org/project/graphifyy/0.9.130/), [source revision 8eb5e25](https://github.com/Graphify-Labs/graphify/tree/8eb5e25e13da200fd8bef51aa07a45626f690acc). Its published wheel has SHA-256 `2c591e202f0b90f5f48cd29243ecbd064673795af09d38e911c3747d38b24846`. The dependency provides structural extraction, resolution, cache handling and directed graph assembly. The FireLens adapter observes the generic extractor's existing syntax trees in a disposable worker to retain source ranges. Neither FireLens distribution contains upstream Python files, patches, models or integrations.

Graphify declares Apache-2.0 and retains historical MIT portions. The copies of [NOTICE](notices/Graphify-NOTICE), [LICENSE](notices/Graphify-LICENSE) and [LICENSE-MIT](notices/Graphify-LICENSE-MIT) in this distribution come unmodified from the pinned wheel.

FireLens is distributed under the [Apache License 2.0](LICENSE.md). The [FireLens notice](NOTICE) identifies its copyright holder and links to the retained [MIT notice for previously released code](notices/FireLens-LICENSE-MIT).

## Grammars

Graphify, Tree-sitter grammars and other dependencies install separately. The [lockfile](uv.lock) identifies their versions and artifact hashes. The following distributions supplement Graphify's base set. FireLens does not vendor or modify them. These license identifiers come from the installed distribution metadata.

| Distribution | Enabled by | Use | Declared license |
| --- | --- | --- | --- |
| [tree-sitter-sql 0.3.13](https://github.com/derekstride/tree-sitter-sql) | Default | SQL syntax | MIT |
| [tree-sitter-html 0.23.2](https://github.com/tree-sitter/tree-sitter-html) | Default | Element ranges and local references | MIT |
| [tree-sitter-css 0.25.0](https://github.com/tree-sitter/tree-sitter-css) | Default | Plain stylesheet syntax | MIT |
| [tree-sitter-dart 0.1.0](https://github.com/efrenbl/tree-sitter-dart) | Default | Declaration boundaries | MIT |
| [tree-sitter-language-pack 0.11.0](https://github.com/Goldziher/tree-sitter-language-pack) | `languages` | R and Erlang | MIT OR Apache-2.0 |
| [tree-sitter-hcl 1.2.0](https://github.com/tree-sitter-grammars/tree-sitter-hcl) | `languages` | Terraform | Apache-2.0 |
| [tree-sitter-ocaml 0.26.0](https://github.com/tree-sitter/tree-sitter-ocaml) | `languages` | OCaml | MIT |
| [tree-sitter-solidity 1.2.13](https://github.com/JoranHonig/tree-sitter-solidity) | `languages` | Solidity | MIT |
| [tree-sitter-vb-dotnet 0.3.0](https://github.com/repowise-dev/tree-sitter-vb-dotnet) | `languages` on supported platforms | VB.NET | MIT |
| [tree-sitter-pascal 0.11.0](https://github.com/jimmckeeth/tree-sitter-pascal) | `pascal` only | Pascal | AGPL-3.0-only |

The optional language pack contains additional compiled grammars. Check the individual grammar notices in the actual packages before redistributing dependencies. The Pascal grammar has its own explicit opt-in.

## Evaluation inputs

- [Agent Retrieval Bench](https://github.com/eyuansu62/agent-retrieval-bench/tree/9e4d68937f29d5967afd62f4f6a24c1478298133) provides [frozen public subsets](https://huggingface.co/datasets/eyuansu71/agent_retrieval_bench/tree/5901e1ee3aff048290db72edf9c63bc498b79ea3). The evaluation stores dataset identifiers and derived measurements. The archives and their source trees stay outside FireLens.
- The [public sample manifest](benchmarks/fixtures/public.json) identifies independent Exercism, Vite and Astro examples by repository, commit and blob. Their respective licenses apply to the fetched sources.
- The optional evaluation counter uses separately installed [js-tiktoken 1.0.21](https://www.npmjs.com/package/js-tiktoken/v/1.0.21) (MIT) with the `o200k_base` encoding. The FireLens distributions include no tokenizer weights or vocabulary.
