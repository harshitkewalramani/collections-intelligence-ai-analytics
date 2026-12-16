# Third-party software and acknowledgements

The code and documentation in this repository are released under the [MIT licence](LICENSE). They depend on the
packages below, which are installed from PyPI and **not redistributed here**. Each package's own licence governs its
use. Versions are pinned in `ai_copilot/requirements.txt`.

Licences below were re-read on 16 December 2026 from the installed package metadata
(`License-Expression`, then `License`, then the licence classifiers) and the licence files each package ships.
Metadata is a starting point, not a legal review.

## Direct dependencies

| Package | Version | Declared licence |
|---|---|---|
| DuckDB | 2.0.1 | MIT (classifier and bundled LICENSE) |
| SQLGlot | 30.40.0 | MIT |
| PyYAML | 6.0.4 | MIT |
| NetworkX | 3.7 | BSD-3-Clause |
| Neo4j Python driver | 6.4.1 | Apache-2.0 AND Python-2.0 (bundled NOTICE) |
| NumPy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| pandas | 3.1.2 | BSD-3-Clause (bundles third-party licence files) |
| HTTPX | 0.29.0 | BSD-3-Clause |
| Anthropic Python SDK | 2.21.0 | Apache-2.0 (vendored component with its own NOTICE) |
| LangChain Core / Community / Text Splitters | 1.9.5 / 0.4.2 / 1.2.0 | MIT |
| FAISS (faiss-cpu) | 1.16.1 | MIT (bundled THIRD_PARTY_NOTICES) |
| FastEmbed | 0.10.0 | Apache-2.0 (bundled NOTICE) |
| Streamlit | 1.68.0 | Apache-2.0 |
| pytest (tests only) | 9.2.0 | MIT |
| Playwright (optional browser checks, not in requirements) | 1.66.0 | Apache-2.0 (bundled NOTICE) |

## Transitive dependencies worth noting

The full list of the 101 packages installed in the development environment, with declared licences and licence-file
paths, is in [docs/THIRD_PARTY_LICENSE_INVENTORY.json](docs/THIRD_PARTY_LICENSE_INVENTORY.json). All are permissive or
weak-copyleft; none is GPL or AGPL. Licences that differ from plain MIT/BSD/Apache:

- MPL-2.0: certifi; tqdm (MPL-2.0 AND MIT); meteorjson (MPL-2.0 AND (Apache-2.0 OR MIT)). MPL-2.0 applies to the
  files of those packages; they are used unmodified and not redistributed here.
- PSF-2.0: typing_extensions, aiohappyeyeballs; greenlet (MIT AND PSF-2.0).
- MIT-CMU: Pillow.
- No `License` or `License-Expression` field, licence declared only by classifier and bundled file: colorama (BSD),
  DuckDB (MIT), itsdangerous (BSD), Jinja2 (BSD), loguru (MIT), tokenizers (Apache-2.0).
- No licence metadata at all: py_rust_stemmers 0.1.8. Its bundled LICENSE file is the MIT licence (copyright qdrant).

## Downloaded at run time, not included

- **Embedding model `BAAI/bge-small-en-v1.5`** (the `Qdrant/bge-small-en-v1.5-onnx-Q` ONNX build, about 65 MB).
  FastEmbed downloads it from Hugging Face on the first document search and caches it under `.cache/`. Its model card
  declares the MIT licence.
- **Neo4j Community Edition** (optional). `ai_copilot/scripts/local_neo4j.py` can download a portable copy and a Java
  runtime into the git-ignored `.cache/` folder. Neo4j Community Edition is distributed by Neo4j, Inc. under GPLv3;
  the Java runtime has its own licence (GPLv2 with the Classpath Exception for OpenJDK builds). Neither is part of
  this repository, and the app works without them, using NetworkX.
- **Language models** (optional). Gemini, Claude or an OpenAI-compatible endpoint are called only if you configure
  your own API key in `.env`. The providers' terms apply.

## Data

No third-party dataset is included. The synthetic demonstration data is generated locally by code in this repository
(MIT). The dataset supplied with the original assessment belongs to its supplier, is not distributed here and is not
covered by this repository's licence. See [docs/PROVENANCE.md](docs/PROVENANCE.md) for what was reused from earlier work.
