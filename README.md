# SimBank KB

SimBank KB is a knowledge base for technology finance research, professional training, and scenario analysis. It models a fictional technology-focused bank and connects business signals to potential client needs, financial and non-financial options, and the evidence needed to evaluate them. The knowledge assets are written in Simplified Chinese.

## Repository contents

| Resource | Contents |
| --- | --- |
| [Handbook and knowledge index](INDEX.md) | 15 chapters covering bank operations, technology sectors, client assessment, lifecycle finance, business development, and risk management |
| [Product and service catalog](catalog/) | 95 product and solution profiles and 12 service entries, organized by company lifecycle and business scenario |
| [Structured knowledge](data/knowledge.json) and [schemas](schemas/) | 149 opportunity-identification rules linked to operating signals, evidence requirements, candidate options, and source references |
| [Case studies](examples/CASES.md) | 25 independent simulations and 6 summaries of publicly reported cases, each with its evidence basis identified |
| [Retrieval and matching](integration/README.md) | An offline keyword search, a reference matcher, and synthetic regression tests |

## Quick start

Run these commands from the repository root with Python 3.9 or later.

```sh
python3 -B retrieval/search.py "GPU" --limit 3
python3 -B tests/match.py examples/compute-procurement.json
```

The search returns the compute procurement profile. The matching example classifies it as `research_only` and identifies repayment evidence as outstanding. The matcher supports research and training workflows.

## Version, sources, and licensing

This review snapshot is based on SimBank KB v1.1.1 and uses knowledge and matching schema version 3.1.0. The [source index](sources/SOURCES.md) records references and verification dates through November 29, 2026. The [manifest](manifest.json) lists repository files and their SHA-256 checksums.

Public redistribution licensing is pending confirmation. Third-party references remain subject to the original publishers' terms.
