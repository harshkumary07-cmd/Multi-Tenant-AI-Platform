# Four-minute Atlas demonstration

Use synthetic data only. The [quick start](../README.md#quick-start)
requires Docker Desktop in Linux-container mode. Reserve port 18473,
use an unused project, a healthy local Ollama with TinyLlama and a private
demo directory. Run the setup before presenting. Never display credentials.

## Prepare

In the same Windows PowerShell session as the quick start, activate the
development virtual environment and allow time for offline evaluation.
Use an empty output location for the synthetic archive. The generator draws
an original synthetic scanned page via the bundled PDF fixture helpers.
The source-tree archive is ignored by Git. Do not overwrite an existing
operator archive. If present, work from a separate checkout.

~~~powershell
Invoke-AtlasDemo exec app python -m scripts.manage_auth provision observer
$demoDir = Join-Path $env:TEMP $project
New-Item -ItemType Directory -Path $demoDir
@("unit,voltage,weight","Solar,18 V,4 kg") | Set-Content -Encoding ascii "$demoDir/Solar.csv"
python -c "from scripts.evaluate_extraction import fixtures; import sys,pathlib; pathlib.Path(sys.argv[1]).write_bytes(next(b for k,b,*_ in fixtures('dev') if k=='scan'))" "$demoDir/scan.pdf"
Invoke-AtlasDemo ps
Invoke-RestMethod http://127.0.0.1:18473/ready
~~~

For the dashboard's historical evaluation tab, follow the
[archive guide](analytics.md). On a fresh disposable instance with no
archive, an approved cached MiniLM snapshot and working Tesseract, use

~~~powershell
if (Test-Path data/evaluations.json) { throw "Use a fresh checkout for the demo archive" }
$env:HF_HUB_OFFLINE = "1"
python -m scripts.evaluate_atlas --split dev
python -m scripts.evaluate_atlas --split final
Invoke-AtlasDemo cp data/evaluations.json app:/app/data/evaluations.json
~~~

The model panel needs a separately generated model run. Use the existing
approved models only, as described in the archive guide. If absent, show
the empty state honestly. The [field benchmark](field-study.md) is a
separate offline report.

## Present

| Time | Action | What to explain |
|---|---|---|
| 0:00?0:30 | Sign in as analyst and show the empty library. | Tenant scope comes from the server session. |
| 0:30?1:05 | Upload Solar.csv and scan.pdf. Inspect the document details. | CSV preserves units and the scanned page uses OCR. Show any warnings. |
| 1:05?1:45 | In document mode ask ?What is Solar voltage?? Expand the citation and repeat. | Read the 18 V value and quoted row. Explain the revision-aware cache hit. |
| 1:45?2:10 | Ask ?What is Neptune population?? | Missing evidence should lead to abstention. Show the final study's false refusals too. |
| 2:10?2:35 | Select General and ask ?Name one planet.? | Show local Ollama and the lack of document citations. If unavailable, explain the failure. |
| 2:35?3:10 | Open Analytics, Health and Evaluations. | Distinguish measured request counts from synthetic evaluations. Show sample size and gaps. |
| 3:10?3:45 | Sign out, sign in as observer, list documents and repeat the Solar question. | This separately provisioned owner has a different, empty tenant. |
| 3:45?4:00 | Show readiness and stop the project. | Mention bounded capacity, local-only TLS rehearsal and remaining deployment blockers. |

~~~powershell
Invoke-AtlasDemo stop
~~~

Do not remove volumes or show live auth headers. Stop only the selected
project. For a recorded browser regression, the existing live Playwright
workflow takes full-page screenshots at 360, 768 and 1440 pixels using
disposable synthetic accounts. Review the files before sharing. Preserve
screenshots outside the commit and avoid exposing developer environment
files, account secrets or operator dashboards.
