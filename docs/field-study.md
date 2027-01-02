# Atlas field benchmark v1

## Protocol fixed before held-out execution

The two hashes in [field_eval.py](../scripts/field_eval.py) lock both source records
and labels in [atlas_field.py](../scripts/atlas_field.py). This is original
AI-authored synthetic material created for this repository. No third-party corpus or licensing grant is assumed. No
customer data, external benchmark, independent template authors or human
adjudication. The author knows both templates. The final split is frozen and
document-disjoint, not blind. Use only development results to choose changes.
Do not select a new configuration after opening the final outputs.

Each split has eight pairs of primary records and conflicting amendments,
14 PDF documents (including a two-page scan and mixed PDF) and two CSVs,
61 document cases and two explicit general questions. Twenty PDF pages
per split. Manuals, policy, experiments, transit or logistics, sales and
inventory use related short declarations. Two longer records per split
contain sixteen additional lines. Same entity families never cross splits.
Numbers and task patterns do repeat. No identical questions or documents.
Largest pairwise word-trigram Jaccard is 0.3125. This check does not rule
out semantic overlap. CSV questions measure keyed lookup, not arithmetic.
Printed synthetic scans lack handwriting and realistic camera noise.
No evidence of general real-world accuracy follows from this design.

## Selection and decision criteria

Choose by complete supported answers on development, rejecting options
that increase unsupported claims or false answers. Break ties in favor of
the current simple default. Compare fixed, token and structure passage
strategies with cosine retrieval against fixed hybrid and reranked hybrid.
Use the selected configuration once on final. Preserve global defaults.
For an optional local model use exact supplied-record sets, then lower
unsupported-value counts and faster warm latency as tiebreakers. Keep
generation outside the deterministic factual path. A single unsupported
claim or false answer warrants investigation before recommending broader
use. A miss on a required case is reported, never silently relabelled.

## Measurement

- Single synthetic owner in an ephemeral real Chroma collection per profile.
  Real PDF parser subprocess, CSV parser, DocumentService, embedding, search
  and Orchestrator. Parsed PDF objects are reused between profiles. A cache
  stub forces misses. Separate live browser tests exercise HTTP and storage.
- MiniLM all-MiniLM-L6-v2, K=5, cosine threshold 0.25 in legacy search.
  Fixed 512 characters with 50 overlap, token/structure 128 with 12 overlap.
  Optional local ms-marco-MiniLM-L6-v2 uses the application manifest.
- Rank distinct documents in first occurrence order within the first five
  chunks. Binary relevance by document, precision denominator five even
  for short returns. Recall, hit, reciprocal rank and discounted gain
  normalized by ideal gain are macro-averaged over 44 positive cases.
  Complete means every labelled document, not necessarily every page.
  A negative accepts retrieval if any filtered chunk survives.
- Answer exactness requires the full source/entity/attribute/value set,
  proper status and normalized quotation containment on the cited page.
  Fact recall is micro-averaged. Number and unit require matching source,
  entity and attribute. Units can match even when values differ. Partial
  means a nonempty proper subset was recovered. Relevance checks document
  IDs. Support also checks the labelled claim and value in the quotation.
  These checks cannot prove semantic entailment outside the fixture grammar.
- Compare normalized PDF characters and whitespace tokens by edit distance,
  exact page text as a strict reading-order proxy, number multisets per page
  and serialized CSV cells. Routing checks explicit modes, nine labelled
  multi/ambiguous intents and expected extraction, clarification or refusal.
  General routing is a classifier check, not unsupervised intent inference.
- Model probes use the two records of each selected family without answer
  labels, schema-constrained arrays, seed 37, temperature zero, 2048 context
  and 256 output tokens. Compare exact value multisets. Six additional
  prompts replay actual retrieved claims through the application copy
  validator, never replacing the returned facts. Two free-text general
  answers use a word-boundary presence check only. Unload between models.
  The first call includes load time. These probes omit live cloud calls.

## Results and interpretation

**Seventeen of 44 answerable final questions were answered fully.** Atlas
found the labelled documents much more often than it recognized the requested
facts. The conservative behavior avoided unsupported answers in these cases
but makes the application unreliable for broad paraphrased Q&A. Keep it a
local beta. See the [ungraded worksheet](review.md) for actual records, outputs
and source snippets.

All measurements below use the frozen field suite, not the earlier
[Atlas synthetic v1](analytics.md) archive. The source baseline is c4feddf.
Evaluator revision field-v1 is the pair of scripts in this change, with data
fingerprints printed by `python -m scripts.atlas_field`. In the comparison
before tuning, development documents were processed on the original application
code. Final labels were not used in selection. No final baseline replay or
post-result adjustment was made.

### What changed

The two development misses had relevant evidence. A price question contained
both a cost verb and a quantity phrase, producing two price tokens. Voltage
questions retained auxiliary words. Two anchored transformations now recover
the subject and exact requested field. Suffix qualifiers and alternate entity
names remain subject to strict matching. The cache fingerprint was advanced.
No neural model was trained. The question forms seen in development are a
narrow basis for the rules.

| Document answer metric | Development before | Development after | Frozen final |
|---|---:|---:|---:|
| Complete positive answers | 42/44 | 44/44 | 17/44 |
| Required claims | 58/60 | 60/60 | 17/60 |
| Exact numbers | 58/60 | 60/60 | 17/60 |
| Units with correct source and key | 58/60 | 60/60 | 17/60 |
| Multi-attribute and conflict completeness | 16/16 | 16/16 | 0/16 |
| Partial answers | 0/44 | 0/44 | 0/44 |
| False refusals | 2/44 | 0/44 | 27/44 |
| Correct abstentions | 17/17 | 17/17 | 17/17 |
| False answers on negatives | 0/17 | 0/17 | 0/17 |
| Relevant citations | 58/58 | 60/60 | 17/17 |
| Supported citations | 58/58 | 60/60 | 17/17 |
| Unsupported returned claims | 0/58 | 0/60 | 0/17 |
| Local document path without a provider | 61/61 | 61/61 | 61/61 |
| Path matched expected action | 59/61 | 61/61 | 34/61 |
| Labelled multi/ambiguous intents | 9/9 | 9/9 | 8/9 |
| Explicit general classification | 2/2 | 2/2 | 2/2 |

Illustrative Wilson 95% intervals are 25.7?53.4% for final completeness and
81.6?100% for abstention. Related questions share documents, so independence
is doubtful and the intervals cannot support a population claim.

**Error analysis.** Of 27 positive misses, eight secondary-field questions
and eight conflict requests used a terminal period after the entity. The
literal boundary check treats a period as part of a potential identifier.
Eight combined requests used a shared subject with additional intervening
words. Three paraphrases needed mappings the grammar lacked. These are
diagnostic patterns, not a proven unique cause per case. All eight sibling
names were distinguished. No final conflicts were reported correctly.
The ambiguous case was refused but missed its intended classification.
The development and final prompts reuse structures within a split, so one
wording change can affect several rows. No OCR errors were necessary to
explain the gap. Future changes need a new independently authored holdout.

### Retrieval and document extraction

Every profile produced 84 chunks for this fixture. Development default before
and after and final default found all 52 labelled document references over
44 positives. Macro recall, hit rate and complete document coverage were
44/44. Precision was 52/220. A complete document hit does not guarantee
that all supporting spans are present. Ranks collapse repeated document IDs
inside the first five chunks. The scores below are sums divided by 44,
rounded for display. Times are milliseconds, nearest-rank P50/P95.

| Profile | MRR numerator | nDCG numerator | Negative retrieval | Search | Whole document query |
|---|---:|---:|---:|---:|---:|
| Dev original fixed | 44 | 44 | 16/17 | 4.41/4.78 | 13.27/14.80 |
| Dev fixed | 44 | 44 | 16/17 | 4.50/5.48 | 14.04/17.21 |
| Dev token | 44 | 44 | 16/17 | 4.51/4.75 | 13.38/14.09 |
| Dev structure | 44 | 44 | 16/17 | 4.65/5.35 | 13.80/16.12 |
| Dev hybrid | 42.5 | 42.893 | 16/17 | 11.57/12.97 | 20.83/23.39 |
| Dev hybrid and rerank | 43.5 | 43.631 | 16/17 | 49.89/68.07 | 58.25/78.12 |
| Final fixed | 40.5 | 41.417 | 16/17 | 4.41/4.94 | 13.34/14.79 |

Each timing pair covers 61 document queries. Embedding P50/P95 was
5.03/6.79 ms before, 5.42/6.87 ms after and 5.07/6.89 ms on final.
The query follows a separate retrieval probe and benefits from warm caches.
All development profiles had identical complete answer counts within each
revision. Hybrid ranks can vary with generated chunk IDs. Structure-aware
splitting can preserve table headers, but these short page elements did not
stress long token windows. No evidence justifies a default change.

| Extraction metric | Dev | Final |
|---|---:|---:|
| Page presence and exact normalized reading order | 20/20 | 20/20 |
| OCR pages processed | 3/20 | 3/20 |
| Character edits | 0/3390 | 0/3307 |
| Word edits | 0/574 | 0/538 |
| Numerical tokens recovered | 72/72 | 72/72 |
| CSV data cells | 16/16 | 16/16 |

These cell scores cover CSV, not arbitrary PDF table reconstruction.
Headers, page numbers, extraction methods and available OCR warnings are
retained in the ingestion pipeline. OCR confidence is not answer confidence.

### Local model comparison

A development pilot with a less specific instruction scored 0, 2 and 0
exact sets out of 16 for TinyLlama, Mistral and Llama 3. The instruction
was clarified on development to isolate requested fields and preserve
units. An earlier interrupted TinyLlama attempt received HTTP 500.
All rows below use the same revised probe. No provider was paid or
contacted outside local Ollama.

| Split / model | Valid | Exact | Complete multi or conflict | Correct absence | Extra values | Cold / warm median ms | Resident MiB | Input / output tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Dev TinyLlama | 15/16 | 0/16 | 0/8 | 0/4 | 40 | 6609 / 188 | 662 | 4352 / 857 |
| Dev Mistral | 16/16 | 9/16 | 5/8 | 4/4 | 13 | 7172 / 703 | 4588 | 4005 / 236 |
| Dev Llama 3 | 16/16 | 8/16 | 4/8 | 4/4 | 18 | 10016 / 516 | 4857 | 3758 / 214 |
| Final Mistral | 16/16 | 2/16 | 2/8 | 0/4 | 28 | 6000 / 656 | 4588 | 4019 / 276 |

Extra values are non-target strings in parseable output. Some belong to
other fields, so this is not a count of fabrications. Every requested
value is numerical with its unit. Cold is one call and warm is 15 calls.
Concurrent host work affects timing. The final Mistral exact-set Wilson
interval is 3.5?36.0%. Model IDs from the local registry were
`tinyllama:latest@2644915ede35`, `mistral:latest@6577803aa9a0` and
`llama3:latest@365c0bd3c000` (digest prefixes).

Copy replay accepted 0/6 TinyLlama attempts (five rejected and one HTTP
500), 0/6 Mistral and 3/6 Llama 3 on development. On final, two Mistral
copies passed and four were skipped because no evidence was selected.
The rejected copies would require extractive fallback. The probe did not
exercise production fallback transport. No 60-second timeout was observed.
General answers matched the expected token on 1/2, 1/2 and 2/2 respectively
on development and 2/2 for final Mistral. Free-text extras were not judged.
Keep the lightweight default. Mistral is an optional experiment, not a
verified factual upgrade.

## Reproduction

Run from a clean repository root with development dependencies, Tesseract,
the approved local MiniLM snapshot and two OMP/MKL threads. Development
reranking requires the exact existing cross-encoder snapshot. Omit that
profile if unavailable and record the omission. Use a new private output
directory. Never point these tools at customer data. Run model probes on
an idle machine because they unload the named local model.

~~~sh
python -m scripts.atlas_field
python -m scripts.field_eval dev dev.json default token structure hybrid rerank
python -m scripts.field_models dev dev.json tinyllama:latest mistral:latest llama3:latest
python -m scripts.field_eval final final.json default
python -m scripts.field_models final final.json mistral:latest
~~~

Use absolute output paths outside the repository in place of the short
filenames above. Reproduction after reading this report is a regression
run, not a fresh blind evaluation. The historical benchmark uses a separate
archive schema. Do not import the raw field JSON into the dashboard.
