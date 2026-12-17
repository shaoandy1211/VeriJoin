# Data preparation

Keep licensed inputs outside this directory. No download or installation occurs when verifying this artifact.

| Resource | Obtain separately | Scope and terms |
| --- | --- | --- |
| Spider 1.0 | [Yale LILY distribution](https://yale-lily.github.io/spider) | Use the development databases from the original Spider distribution. Consult its data notice and the original database terms. The license on the evaluation scripts does not establish rights to redistribute the databases. |
| BIRD | [BIRD project](https://bird-bench.github.io/) and [development release 20251106](https://huggingface.co/datasets/birdsql/bird_sql_dev_20251106/tree/3c11fb193e5439b338e23677fa0aae11e8b85db9) | Use development SQLite databases. The release card lists CC BY-SA 4.0. Check individual source terms. |
| RBAC-Text2SQL | [Pinned benchmark data](https://huggingface.co/datasets/sharkiefff/RBAC-Text2SQL-Benchmark/tree/3130959309f72adf6a0aef37df02411976e3b394) | The card lists CC BY 4.0. Use the column-level v3_no_sm files for Spider and BIRD. This permission does not relicense underlying databases or evaluator code. |
| Optional protocol v2 | [Benchmark repository at the study revision](https://github.com/2020dfff/RBAC-Text2SQL-Benchmark/tree/c84250ae5ffebc1ce50cf57d8011ca5afd2bf159) | Independently confirm permission and inspect the source before execution. No external benchmark code or license grant is included here. |
| Models | [Qwen3.6-35B-A3B](https://huggingface.co/Qwen/Qwen3.6-35B-A3B) and [Qwen3.8-27B](https://huggingface.co/Qwen/Qwen3.8-27B) | Obtain the model, tokenizer and chat template under the terms of the corresponding revision. Record the exact revisions used in any new run. |

The two benchmark filenames follow `CORPUS/column_level_rbac_dataset_CORPUS_v3_no_sm.json`, replacing both occurrences with `spider` or `bird`. Use one local, quiescent, sidecar-free database per folder, named `DB/DB.sqlite`. Compute its digest from the parent folder with the command below.

```sh
python -B -c "import hashlib,pathlib,sys;print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())" DB/DB.sqlite
```

## Two accepted inputs

Supply a UTF-8 JSON Lines file. Each line has exactly the keys in the matching contract below. Paths inside the file are relative to its parent and cannot contain parent traversal, links or drive names. These are field definitions only. All problem content stays local.

1. With `--benchmark`, use `corpus` (spider or bird), `records` (relative path to the matching JSON array), `database` (relative SQLite path) and `sha256` (lowercase digest of those database bytes). Use one entry per database. The database stem must match the source database identifier.
2. Without that switch use `database`, `sha256`, `question`, `context`, `allow`, `deny` and `reference`. Supply a single shared context string, empty if absent. Both actor objects have exactly `role` (a nonempty role name) and `policy` (a mapping from tables to lists of permitted columns). An empty list removes the table. A wildcard includes every column of that table. Supply the trusted canonical reference only for independent leak checks and scoring. Pre-paired inputs assume the provider has established role labels.

For the held-out protocol use all development database stems in the two upstream releases after excluding the six SHA-256 hashes of UTF-8 development stems in [db_split.json](db_split.json). These are identifiers, separate from database byte digests. The split fingerprint identifies the original split record. The public file is a reduced description. Check that the remainder has 16 Spider and nine BIRD databases, with no duplicates. Anonymous cluster numbers correspond to ascending database names across both corpora.

The benchmark loader groups explicit JOIN cases by corpus, database, question identifier, exact input and canonical reference. It requires both permission states. Within a state it minimizes the missing-column count, then the seeded digest of the record digest, then the record digest. The selected pair must agree on context. Keys and order use compact, sorted UTF-8 JSON and seed 20261215. Compare the full count with 1,222 before interpreting a new run. The 883 single-missing candidates use release metadata. The 755 strict cases require complete reference binding, no missing table and exactly one missing column on the denied side. The corresponding comparable counts are 1,219, 880 and 752 after reference timeouts. Only the frozen verification path supplies those sensitivity strata.

## Optional external evaluator

Provide the licensed benchmark's `evaluation` and `data_process` modules and their dependencies on your own Python import path. Keep the checkout outside this package. The adapter uses the prediction policy checker, refusal classifier, execution callback and timestamp and DISTINCT normalizers. It binds read-only cursors for the trusted reference first and for the role candidate second, and applies the 30-second callback limit. Use a dedicated serial process because the adapter temporarily binds callback functions. The verifier never imports this optional dependency. The supplied parser and numerical pins are for Python 3.12. The timeout package is an optional adapter dependency.

For a controlled replication, record input digests, the exact database and benchmark releases, cohort count, Python and SQLite versions, external dependency hashes, tokenizer, model revision, seed, decoding limits and service scheduling. Do not publish private inputs, prompts or individual responses.
