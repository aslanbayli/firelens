# Third-party components

FireLens depends on [Graphify 0.9.130](https://github.com/Graphify-Labs/graphify/tree/8eb5e25e13da200fd8bef51aa07a45626f690acc) (PyPI distribution graphifyy). The published wheel has SHA-256 2c591e202f0b90f5f48cd29243ecbd064673795af09d38e911c3747d38b24846. It provides structural extraction, resolution, cache handling and directed graph assembly. The FireLens adapter passes syntax trees through the generic extractor in a disposable worker to retain source ranges. FireLens ships no upstream Python source, modified upstream files, models or integrations.

The dependency declares Apache-2.0 and retains historical MIT portions. The copies of [NOTICE](notices/Graphify-NOTICE), [LICENSE](notices/Graphify-LICENSE) and [LICENSE-MIT](notices/Graphify-LICENSE-MIT) in this distribution come unmodified from the pinned wheel. The original FireLens implementation is covered by [its MIT license](LICENSE.md).

Graphify, its Tree-sitter grammars, and all other dependencies are installed separately. The lockfile records their distributions, versions and hashes. Their own licenses apply. The optional language pack includes a large collection of compiled grammars. No upstream endorsement is implied.

## Supplemental syntax trees

The default install also uses three separately installed MIT-licensed grammars.
[tree-sitter-html 0.23.2](https://github.com/tree-sitter/tree-sitter-html) supplies markup element ranges and local references.
[tree-sitter-css 0.25.0](https://github.com/tree-sitter/tree-sitter-css) handles plain stylesheets outside the upstream theme extractor.
[tree-sitter-dart 0.1.0](https://github.com/efrenbl/tree-sitter-dart) verifies declaration boundaries in Dart.
FireLens does not vendor or modify those grammars.
