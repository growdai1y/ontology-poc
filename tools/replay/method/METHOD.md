# Paired diagnostic retrieval v1.0

This method ranks observations worth inspecting. A ranked hypothesis can be wrong. Neither arm claims a cause. The method and tests were written using synthetic records before the implementer received any case material.

## Run

Use Python 3.10+ with the standard library. From the directory containing the method, run

```sh
sha256sum -c SHA256SUMS
python3 -m unittest -v test_engine
python3 engine.py INPUT.json --out RESULTS.json
```

The command always runs both arms. The result records the SHA-256 of the input bytes. No labels, per-run tuning, source-specific keywords, skip lists, or model calls are used. Each run is evaluated separately. Compare ranks and evidence from the two arms. Their scores have different scales.

## Input schema

Use a UTF-8 JSON object. Each array element is an object with the named fields. Fields are strings except where noted. An empty string denotes a missing value. IDs are globally unique and exclude NUL.

| Field | Content |
| --- | --- |
| symptom | Free text describing the final observation |
| events | id, run, seq (integer), time_ns (integer), thread, level, component, object, file, line (integer), function, text |
| sites | id, package, file, line (integer), function, excerpt |
| links | source, target, kind |

The link kinds are `emitted_at` from event to site, `calls` from caller site to callee site and `next` from event to following event. Unknown or unresolved links are ignored. The caller supplies trusted extraction and ordering. Only seq establishes precedence. Equal seq values are simultaneous. Timestamps and line numbers are carried by the input for inspection.

## Shared retrieval rules

1. Select the last event containing the case-folded query as a substring, falling back to the last maximal BM25 match on raw text. Require positive token overlap somewhere in that run. Report every match considered and all simultaneous winning endpoints. Restrict the observation graph to these endpoints and strictly earlier events. Keep the supplied static call graph.
2. Rank earlier alerts against the symptom. Level weights are 1 for warning, 2 for error, 3 for critical or fatal and 0 for other levels. Exact aliases are in `LEVELS`. Rank ordinary activities strictly before every top alert against the combined texts of the tied leaders. With no earlier alert, use the endpoint as the activity reference. Both arms use this same rule. Different leading alerts can therefore change the second retrieval query and its admissible prefix.
3. Use Unicode alphanumeric tokens split on punctuation and underscores, case-folded, without stemming. Each document contains event text, component, object, thread, file and function plus the attached sites' package, file, function and excerpt. Use Okapi BM25 with k1 = 1.2, b = 0.75, positive log IDF and distinct query terms.
4. Make the graph undirected and unweighted. Include all supplied links within scope, plus one hub per distinct nonempty value within each of object, thread and component. Start a random walk from equal mass on normalized document relevance and uniformly distributed references. Use 12 iterations and restart probability 0.25. Isolated nodes have self-loops.
5. OFF sums BM25, walk mass, proximity and severity divided by 3. Divide the first two terms by their respective candidate maxima, keeping all-zero features at zero. Proximity is 1 / log2(1 + d), where d is the number of distinct sequence steps to the latest reference. ON starts from this identical score.

## ON rule schema

The extra rules interpret existing field and edge types. The weights are explicit heuristics. Identity receives more weight than concurrent context because one execution thread or component may cover many objects.

| Predicate for an earlier event A and later event B | Points |
| --- | ---: |
| Both have the same nonempty object | 3 |
| Both map to the same site, or their sites share a direct call edge in either direction | 2 once |
| Both have the same nonempty thread | 1 |
| Both have the same nonempty component | 1 |

- A link requires a positive sum. Its strength is the sum divided by 7.
- Add the strongest link to a reference. For alert candidates also add the strongest link to a strictly later, pre-endpoint alert. Each category contributes at most one point. For each maximum, keep the earliest matching sequence position and all tied witnesses there.
- Add 0.5 for an alert with a witness if no earlier alert shares any of the relation types connecting it to its retained witnesses. This favors the first observed alert in a related sequence.
- A witness maps a category to later event IDs and their shared predicates. Follow the original links to verify sites and call direction. The method does not infer actual call execution from static adjacency.

## Reading results and limits

Each run contains paired `off` and `on` results. `events` lists prior alerts and `activities` lists earlier nonalerts. Sites and objects inherit their best associated event score with all maximizing event IDs. Activity projections are separate. Entries display rank, ID, score and tie count. Scores are rounded to eight decimals before competition ranking. Top 10 rows per list are shown in ID order within ties. Full leading event and activity ties are recorded separately. Neither arm resolves ties by ID.

A chain requires a unique alert and endpoint. It may include a unique earlier activity. OFF records temporal order only. ON additionally requires a direct positive association for every step. A missing chain, mapping, or unique leader can prompt abstention. Inspect the emission conditions, callers and execution traces before drawing conclusions. A common thread, reused identity, or shared location may be incidental. Unrecognized level labels count as ordinary events. A textual endpoint fallback can select a weak match. Multiple runs do not establish counterfactual effects.

The pair isolates the added scoring and chain rules under a common evidence and display budget. It does not test extraction quality or prove that an ontology is necessary. Alert comparisons can take quadratic time. The synthetic tests verify mechanics and isolation, not real-world diagnostic accuracy.
