# Labelling guide: DevReady matching evaluation

This guide defines how candidate–job pairs are labelled for the Phase 5.4 evaluation. Every pair is judged the same way, whoever labels it and whenever.

## The question to answer

> *Looking only at this person's GitHub work, would it be reasonable for them to apply to this job, and would a recruiter take the application seriously?*

Judge the evidence in the profile, not what the person might know privately. Ignore location, salary, language of the posting and visa needs: matching does not model them yet.

| Label | Meaning | Typical signs |
|---|---|---|
| **2 — relevant** | A good fit. They could apply today. | The core stack of the job (language plus main framework or platform) is demonstrated in recent repositories, and the role type fits (for example backend work for a backend job). |
| **1 — partial** | A plausible stretch. Some core requirements are shown, and the rest look learnable. | Same role family but a different main framework; or the right stack but a clearly different seniority; or half of the must-have skills shown. |
| **0 — not relevant** | Not a realistic application. | A different role family (sales, nursing, design-only), or none of the core technical requirements shown. Shared generic words ("team", "agile", "cloud") do not count. |

Tie-breakers:

- If you hesitate between two labels, choose the **lower** one.
- Seniority alone moves a label down by at most one step (2 → 1), never to 0.
- A job with a very short or vague description is judged on what it states. If it states nothing technical, the label is 0.

## Workflow

1. **Corpus**: `python -m evaluation.export_corpus` freezes the eligible jobs into `evaluation/data/corpus.json`. Do this once per evaluation round. Labels refer to it by job ID. Eligible means active, normalized by the current code and taxonomy, and with at least one skill, so run the reviewed backfill first. The export prints the corpus `fingerprint`; note it with the labels. Every report repeats it, and loading refuses a corpus edited after export.
2. **Profile**: save the frozen `/match` request as `evaluation/data/profiles/PNN.json`:

   ```json
   {"profile_id": "P01", "split": "test", "request": { "...the POST /api/v1/analyses/match body..." }}
   ```

   - `P00` is the project owner. Volunteers are `P01`, `P02` and so on.
   - Splits are by profile. `dev` (P00 plus two volunteers) is used for tuning. `test` (everyone else) is evaluated only once per release candidate.
3. **Pool**: `python -m evaluation.run_eval pool --profile P01` appends that profile's blind pool to `labels.csv`: the top 10 of every system, plus 2 random jobs, shuffled. The sheet does not show which system found a job. Do not run the systems yourself while labelling.
4. **Label**: fill in `relevance` (0, 1 or 2) and `labelled_at` (YYYY-MM-DD) for each row. Read the job's full description in `corpus.json`, not only the title. Use `note` for anything unusual.
5. **Second pass**: at least 7 days later, re-label about 20 % of the pairs without looking at the first labels. Add them as new rows with `pass` = 2. Then run `python -m evaluation.run_eval agreement`; it reports exact agreement and quadratic weighted kappa.
6. **Evaluate**:
   - `python -m evaluation.run_eval evaluate --split dev` while tuning.
   - `... --split test --confirm-test-run` once per release candidate. Every test run is appended to `test_runs.log`.

## Consent and privacy

- Only include volunteers who have given written consent. The consent must cover public GitHub data only, use for offline evaluation only, and withdrawal at any time with deletion. Keep consent records **outside** this repository.
- `evaluation/data/` is gitignored. Never commit profiles, labels or corpus files, and never paste them into issues or pull requests. Keep your own private backup.
- Reports that leave your machine contain only pseudonymous profile IDs and aggregate numbers.
- On withdrawal: delete `profiles/PNN.json` and that profile's rows in `labels.csv`, and do not reuse the ID.
