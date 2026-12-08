# Consumer intelligence validation (ci-validation-1), mock Apify transport only

**36/38 cases pass.** No network call, no live collection, no spending. All records are synthetic, for a fictional brand.

| Group | Passed |
|---|---|
| discovery | 4/4 |
| pagination | 5/5 |
| dedup | 5/5 |
| provenance | 5/5 |
| coverage | 5/5 |
| sentiment | 5/7 |
| comparison | 3/3 |
| report | 4/4 |

| Case | Group | Scenario | Expected | Result | Observed |
|---|---|---|---|---|---|
| S1 | discovery | Brand with website, product and competitor | official site from analyst input; brand and competitor listings attributed correctly; social profile, Reddit thread and YouTube video found | PASS | site=https://www.brightleafoats.example (analyst_input) listings={'B0SYNTH001': ('brand', None), 'B0SYNTH002': ('competitor', 'Competitor Alpha Oats')} social=['instagram'] reddit=1 youtube=1 |
| S2 | discovery | No website given: official site found from search | official site taken from the brand's own domain, labelled as found by search (to be confirmed) | PASS | site=https://www.brightleafoats.example basis=search_result |
| S3 | discovery | Look-alike reseller domain ranks above the real site (no website given) | the look-alike is never proposed as the official site; the brand's own domain is, labelled as found by search | PASS | site=https://www.brightleafoats.example basis=search_result |
| S4 | discovery | Brand with no search results | run completes; nothing invented; every review source reported as not found | PASS | status=partial outcomes={'collected': 1, 'not_found': 1, 'inaccessible': 1, 'not_supported': 1} items=0 |
| P1 | pagination | Dataset larger than one page (600 records, record limit 500) | 500 records read in two pages of 250; maxItems=500 sent; nothing beyond the limit | PASS | retrieved=500 page_offsets=[0, 250] maxItems=[500, 500] |
| P2 | pagination | Multi-page dataset with an empty record in the first page and a hidden field | every non-empty record read (499 of 500 positions; no early stop at a short page); hidden '#' fields not stored | PASS | retrieved=499 of 499 non-empty; stored records with hidden field=0 |
| P3 | pagination | Transient HTTP 503 on a dataset page | retried; all records read | PASS | status=succeeded retrieved=20 |
| P4 | pagination | Requested record limit above the hard ceiling | clamped to the hard limit (500); the Actor is never asked for more | PASS | limit stored=500 max maxItems sent=500 |
| P5 | pagination | Actor run fails after producing records | status partial; records kept; reason recorded | PASS | status=partial accepted=10 reason='Apify run FAILED: crashed after 10 items' |
| D1 | dedup | Same review id twice in one dataset | stored once; counted as a duplicate | PASS | stored=2 duplicates=1 |
| D2 | dedup | Same text with different case and spacing, different ids | linked as a duplicate of the first; counted once in the report | PASS | stored=2 linked=1 unique_in_report=1 |
| D3 | dedup | Identical text posted on two platforms with different links (copy-paste) | linked as one record across platforms; both source links kept | PASS | copies stored=2 linked=1 distinct links kept=2 |
| D4 | dedup | Similar but different reviews | not linked (no false duplicates) | PASS | linked=0 of 3 distinct reviews |
| D5 | dedup | Same collection run again for the same deal | no new records stored; duplicates counted | PASS | items before=60 after=60 duplicates in rerun=70 |
| V1 | provenance | Every collected record carries its provenance | platform, Actor, Actor run, dataset, run, job, collection method, verification status, content hash, collection time | PASS | records=60 missing={} items_without_provenance=0 |
| V2 | provenance | Reddit post that links to an image host | the stored link is the Reddit thread, not the image or external page | PASS | stored url=https://www.reddit.com/r/IndianFood/comments/abc1/brightleaf_review/ |
| V3 | provenance | Author handles | never stored in clear: pseudonymous key on the item, raw record pseudonymised | PASS | handles found in storage=0; items with pseudonymous key=60 |
| V4 | provenance | Credential-like parameter in a record link | removed before storage | PASS | stored url=https://www.amazon.in/review/R1?ref=x |
| V5 | provenance | Mock collection is labelled | every record marked synthetic / apify_mock; report data status SYNTHETIC with a warning first in the limitations | PASS | verification={'synthetic'} method={'apify_mock'} data_status=synthetic |
| C1 | coverage | One collection with mixed outcomes | collected, partial (records then failure), technical failure, inaccessible and not supported are each reported with the right outcome, and the counts add up | PASS | outcomes={'collected': 5, 'collection_failed': 1, 'inaccessible': 1, 'not_supported': 1} statuses=['amazon_reviews:succeeded', 'brand_website_reviews:unsupported', 'instagram_ads:inaccessible', 'instagram_comments:failed', 'reddit:partial', 'youtube_comments:succeeded'] |
| C5 | coverage | Spend cap reached during a collection | the remaining sources are reported as blocked by a spend limit, with the reason, and never as failures | PASS | blocked=[('instagram_comments', 'spend cap reached before this source started'), ('youtube_comments', 'spend cap reached before this source started')] listed as failures=0 |
| C2 | coverage | Every planned source is accounted for | the outcome counts add up to the number of collection jobs and use only the defined vocabulary | PASS | jobs=8 summary coverage={'not_run': 0, 'pending': 0, 'collected': 6, 'not_found': 0, 'inaccessible': 1, 'unclassified': 0, 'not_supported': 1, 'blocked_by_policy': 0, 'collection_failed': 0} |
| C3 | coverage | Marketplace without a collector (Flipkart listing found by search) | reported as not supported, with the reason; never silently dropped | PASS | flipkart listings discovered=1 jobs=[('flipkart', 'unsupported', 'no Apify Actor configured for Flipkart reviews')] |
| C4 | coverage | Sources not collected are explained in the report | limitations state that a missing source is a coverage gap, not evidence of no complaints | PASS | limitation present |
| A1 | sentiment | Labelled set: clear, negation, contrast, Hinglish and neutral sentences (21) | at least 90% classified as labelled (rule-based lexicon) | PASS | accuracy=95% (21/22); wrong=[('It was never stale, always fresh.', 'positive', 'mixed')] |
| A2 | sentiment | Sarcasm (2 sentences) | detected as negative | NOT DETECTED (known limitation) | misread=[('Oh great, another leaking carton. Just perfect.', 'positive'), ('Wow, only three weeks for a refund, amazing service.', 'mixed')] |
| A3 | sentiment | Complaint aspects are assessed per clause | 'tastes great but the packaging leaks' is a packaging complaint, not a taste complaint | PASS | aspects=['packaging'] |
| A4 | sentiment | Themes on single brand records (6) | each record lands in the expected theme and polarity bucket | PASS | missed=[] |
| A7 | sentiment | Complaint stated without any negative cue word ('second order was different from the first, batch changed') | classified as negative and shown as a negative theme | NOT DETECTED (known limitation) | sentiment=neutral; consistency theme shown in the report=False (a theme whose records are all neutral appears in neither theme section) |
| A5 | sentiment | Labels and method stated | sentiment and themes labelled rule-based; method and its limits stated; small sample flagged as anecdotal | PASS | label='Rule-based classification (not a customer statement)' anecdotal_flag=True |
| A6 | sentiment | Accounts are never classified as paid or fake | no account-level paid/fake/bot label anywhere in the report; near-identical wording is described as a pattern, not a finding | PASS | account-label keys=[]; note='near-identical wording is a pattern for review, counted once as evidence; it is not a finding that the items are paid or fake' |
| K1 | comparison | Reviews from the competitor's own listing | kept out of the brand's sentiment, complaints and implications; reported separately as competitor reviews | PASS | brand sentiment={'positive': 4} competitor listing records=6 competitor sentiment={'negative': 6} |
| K2 | comparison | Comparative statements in brand records (6) | each attributed to the side it favours | PASS | 6/6 correct; wrong=[] |
| K3 | comparison | Competitor figures in the report reconcile with the stored records | competitor listing review counts equal the stored records for that competitor | PASS | stored={'Competitor Alpha Oats': 10} report={'Competitor Alpha Oats': 10} |
| R1 | report | Report figures reconcile with the stored records | unique records, platform volumes, sentiment counts and theme totals all add up | PASS | {'unique_records': True, 'platform_sum': True, 'sentiment_sum': True, 'themes': True, 'sections': True} unique=29 brand=19 sentiment_total=19 |
| R2 | report | Every verbatim in the report is traceable | text identical to a stored record, with a link | PASS | examples=15 untraceable=[] |
| R3 | report | Exports | Markdown with all section headings; valid DOCX and PDF | PASS | sections covered by headings=25/25 docx=40752 bytes pdf=198387 bytes |
| R4 | report | Investment implications | derived by fixed rules, labelled as analyst interpretation, and stating that synthetic findings carry no weight | PASS | implications=3 |
