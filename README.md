# encode-metadata-smk

A [Snakemake](https://snakemake.readthedocs.io/) workflow that turns
[ENCODE](https://www.encodeproject.org/) metadata reports into Parquet tables using
[Polars](https://pola.rs/).

## Description

Each run writes one immutable snapshot under `results/<run_id>/`. A provenance
table records the URL, fetch time, byte count and SHA-256 of every report.

```
config/reports.tsv     report_id + url, one row per ENCODE object type
      |
fetch_report           aria2c -> results/<run_id>/reports/<report>.raw.tsv
complete_report        fetch the rows the portal left out, or fail
clean_report           strip banner line, qsv fmt -> reports/<report>.tsv
report_parquet         snake_case columns -> parquets/<report>.parquet
      |
provenance             url, fetched_at, bytes, sha256, rows, columns
summary_card           headline numbers, rendered with Typst
```

| Path under `results/<run_id>/` | Contents |
| --- | --- |
| `reports/<report>.raw.tsv` | the portal's bytes, kept so a cleaning change costs no download |
| `reports/<report>.tsv` | banner stripped, reformatted |
| `parquets/<report>.parquet` | one row per object, `snake_case` columns |
| `report/provenance.tsv` | what was fetched, when, and how big |
| `report/summary.{typ,png}` | headline numbers for the snapshot |

`docs/pipeline-rulegraph.png` shows the rules. `docs/pipeline-dag.png` shows the
jobs of a three-report run. Regenerate both after changing rules:

```sh
snakemake --profile profiles/local --rulegraph -q | dot -Tpng -o docs/pipeline-rulegraph.png
snakemake --profile profiles/local --dag -q --config 'fetch=[annotation,experiment,file]' \
    | dot -Tpng -o docs/pipeline-dag.png
```

### Tables

- `config/reports.tsv` is committed, so the exact field set requested from
  ENCODE is version controlled. The workflow rejects a repeated `report_id`,
  because two jobs would race on one output.
- Report IDs are stored in the sheet because the URL's `type=` parameter does
  not determine them. `IDRQualityMetric` is served as `idr_quality_metric`.
- Column names spell out `%` as `pct` and `#` as `num` before slugifying. Plain
  slugify drops both and merges `% of chimeric reads` with `# of chimeric reads`.
  Any remaining collision gets a `_2` suffix.

### Completeness

ENCODE's `report.tsv` can stop early and still answer HTTP 200. On 2026-12-29 it
sent 264 of 457 `image` rows and none of 421 `reference_epigenome` rows.
`complete_report` compares each report with the portal's object count, fetches
the missing rows in small batches, and fails if any are still missing.
`<report>.raw.tsv` keeps the original response.

The sheet lists every portal type except `RNAExpression`. ENCODE has disabled
that endpoint.

### Access mode

Anonymous reports omit unreleased objects. `netrc` in `config/config.yaml`
selects the mode: `true` for `~/.netrc`, a path, or `false` for anonymous.

## Getting Started

### Dependencies

- Linux x86-64.
- [pixi](https://pixi.sh/) on `PATH`.
- Network access to GitHub and `www.encodeproject.org`.
- An ENCODE access key for authenticated snapshots.
- A SLURM cluster for `profiles/slurm`.

### Installing

```sh
git clone https://github.com/ramirc0/encode-metadata-smk.git
cd encode-metadata-smk
pixi install
cp config/config.yaml.template config/config.yaml   # then set run_id
```

An authenticated snapshot needs a netrc file with mode 600 and a
`machine www.encodeproject.org` entry. The workflow checks it before any job
starts, because aria2c falls back to anonymous when the file is unusable.

### Executing program

```sh
pixi shell                                          # launcher env
snakemake --profile profiles/local                  # local
pixi run slurm 2026-12-29                           # SLURM, run_id as argument
snakemake --profile profiles/local -n -p            # dry run
snakemake --profile profiles/local --config fetch='[lab,award]'   # two reports
pixi run test                                       # unit tests
pixi run smoke                                      # two reports from the live API, anonymous
pixi run lint                                       # ruff check, ruff format --check, numpydoc lint
```

`run_id` names the snapshot directory. Use the snapshot date and bump it for a
fresh pull. Earlier snapshots stay untouched.

The launcher env (`pixi.toml` at the root) has Snakemake and its plugins. Rule
tools (`polars`, `python-slugify`, `aria2c`, `qsv`, `typst`) come from a second
pixi workspace, `workflow/envs/`. Add a rule dependency with `pixi add <pkg>`
there.

## Help

- **Every rule reran.** A change to the rule env's packages reruns every rule,
  `fetch_report` included. So does moving the workdir. Rerunning an existing
  `run_id` then overwrites that snapshot. Pass `--rerun-triggers mtime` to keep it.
- **pixi says the environment directory has moved.** Pixi environments hold
  absolute paths. Remove `.pixi/envs` and `workflow/envs/.pixi/envs`, then run
  `pixi install`.

```sh
snakemake --help
```

## Authors

Christian Ramirez ([@ramirc0](https://github.com/ramirc0))

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE).

## Acknowledgments

- [igvf-metadata-smk](https://github.com/ramirc0/igvf-metadata-smk), the IGVF counterpart.
- [snakemake-software-deployment-plugin-pixi](https://github.com/cademirch/snakemake-software-deployment-plugin-pixi)
